"""多裁判結構化比較矩陣元件 (Lexpand Matrix View & Multi-Format Export)。"""
import io
import json
import re
import zipfile
from typing import Any, Dict, List
from xml.sax.saxutils import escape as _xml_escape

import pandas as pd
import streamlit as st

MATRIX_COLUMNS = [
    "案號",
    "法院與日期",
    "核心事實差異",
    "適用法條",
    "實務見解立場",
    "裁判結果／逆轉關鍵",
    "備考引註重點",
]


def _clean_text(val: Any, max_len: int = 240) -> str:
    txt = str(val or "").replace("**", "").replace("\r", " ").strip()
    txt = re.sub(r"\s+", " ", txt)
    if len(txt) > max_len:
        return txt[: max_len - 1] + "…"
    return txt


def _format_laws(laws_val: Any) -> str:
    if isinstance(laws_val, list):
        return "、".join(_clean_text(x, 40) for x in laws_val[:6] if str(x).strip()) or "—"
    return _clean_text(laws_val, 100) or "—"


def _extract_llm_matrix_fields(items: List[Dict[str, Any]]) -> Dict[str, Dict[str, str]]:
    """單次結構化 Gemini 萃取各裁判之爭點立場與引註重點；離線或失敗時回傳空字典。"""
    try:
        from llm_client import generate_content, parse_json_response
        snippets = []
        for it in items:
            cid = str(it.get("case_id") or it.get("case_number") or it.get("title") or "")
            body = str(it.get("holding") or it.get("main_holding") or it.get("summary") or it.get("full_text") or "")[:450]
            snippets.append({"case_id": cid, "text": body})
        prompt = (
            "請針對以下多筆台灣司法裁判，以 JSON 陣列輸出每筆的結構化欄位："
            '[{"case_id":"...","facts":"核心事實差異(40字內)","stance":"實務見解立場(50字內)","exam_tip":"備考引註重點(45字內)"}]。\n'
            f"資料：{json.dumps(snippets, ensure_ascii=False)}"
        )
        raw = generate_content(prompt, temperature=0.1, response_mime_type="application/json")
        parsed = parse_json_response(raw)
        out: Dict[str, Dict[str, str]] = {}
        if isinstance(parsed, list):
            for row in parsed:
                if isinstance(row, dict) and row.get("case_id"):
                    out[str(row["case_id"])] = row
        return out
    except Exception:
        return {}


def build_judgment_matrix_df(judgments: List[Dict[str, Any]], use_llm: bool = False) -> pd.DataFrame:
    """將 2~8 篇裁判組裝為結構化比較矩陣 DataFrame。"""
    selected = [j for j in (judgments or [])[:8] if isinstance(j, dict)]
    llm_map = _extract_llm_matrix_fields(selected) if (use_llm and selected) else {}

    try:
        from judicial_appeal_chain import infer_disposition_intelligence
    except Exception:
        infer_disposition_intelligence = None

    rows: List[Dict[str, str]] = []
    for j in selected:
        cid = _clean_text(j.get("case_id") or j.get("case_number") or j.get("precedent_id") or j.get("title") or "未命名案號", 60)
        court = _clean_text(j.get("court") or "司法院／各級法院", 30)
        dt = _clean_text(j.get("date") or j.get("jud_date") or "", 20)
        court_date = f"{court}（{dt}）" if dt else court

        raw_body = str(j.get("holding") or j.get("main_holding") or j.get("summary") or j.get("full_text") or "")
        disp_info = {}
        if infer_disposition_intelligence is not None:
            try:
                disp_info = infer_disposition_intelligence(
                    str(j.get("case_type") or ""),
                    raw_body[:300],
                    raw_body,
                ) or {}
            except Exception:
                disp_info = {}

        llm_row = llm_map.get(cid, {})
        facts = _clean_text(llm_row.get("facts") or j.get("issue") or j.get("case_cause") or raw_body[:100] or "—", 120)
        laws = _format_laws(j.get("laws_cited") or j.get("cited_laws"))
        stance = _clean_text(llm_row.get("stance") or raw_body[:150] or "—", 160)
        result_col = _clean_text(
            disp_info.get("conclusion_label") or disp_info.get("outcome") or j.get("ruling") or j.get("status") or "參見裁判主文",
            100,
        )
        exam_tip = _clean_text(
            llm_row.get("exam_tip") or j.get("exam_application_hint") or f"引用 {cid} 並核對適用條文：{laws}",
            120,
        )
        rows.append({
            "案號": cid,
            "法院與日期": court_date,
            "核心事實差異": facts,
            "適用法條": laws,
            "實務見解立場": stance,
            "裁判結果／逆轉關鍵": result_col,
            "備考引註重點": exam_tip,
        })

    return pd.DataFrame(rows, columns=MATRIX_COLUMNS)


def _escape_csv_cell(val: Any) -> Any:
    if isinstance(val, str) and val and val[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + val
    return val


def export_matrix_csv(df: pd.DataFrame) -> bytes:
    safe_df = df.copy()
    for col in safe_df.columns:
        safe_df[col] = safe_df[col].map(_escape_csv_cell)
    return safe_df.to_csv(index=False).encode("utf-8-sig")


def _col_letter(idx_1based: int) -> str:
    res = ""
    n = idx_1based
    while n > 0:
        n, rem = divmod(n - 1, 26)
        res = chr(65 + rem) + res
    return res


def export_matrix_xlsx(df: pd.DataFrame) -> bytes:
    """匯出 Excel (.xlsx)；若環境無 openpyxl，自動以標準庫 OpenXML 封裝有效 .xlsx。"""
    try:
        import openpyxl  # type: ignore
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "裁判比較矩陣"
        def _clean_cell(val: Any) -> str:
            if val is None or (isinstance(val, float) and pd.isna(val)):
                return ""
            s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", str(val))
            if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
                s = "'" + s
            return s

        ws.append([_clean_cell(col) for col in df.columns])
        for row in df.itertuples(index=False, name=None):
            ws.append([_clean_cell(c) for c in row])
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()
    except ImportError:
        pass

    def _clean_xml_cell(val: Any) -> str:
        if val is None or (isinstance(val, float) and pd.isna(val)):
            return ""
        s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", str(val))
        if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
            s = "'" + s
        return s

    all_rows = [[_clean_xml_cell(col) for col in df.columns]] + [[_clean_xml_cell(c) for c in row] for row in df.itertuples(index=False, name=None)]
    sheet_rows = []
    for r_idx, row in enumerate(all_rows, 1):
        cells = []
        for c_idx, val in enumerate(row, 1):
            ref = f"{_col_letter(c_idx)}{r_idx}"
            cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{_xml_escape(val)}</t></is></c>')
        sheet_rows.append(f'<row r="{r_idx}">{"".join(cells)}</row>')

    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(sheet_rows)}</sheetData>'
        "</worksheet>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        "</Types>"
    )
    rels_root = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="裁判比較矩陣" sheetId="1" r:id="rId1"/></sheets>'
        "</workbook>"
    )
    workbook_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        "</Relationships>"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels_root)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return buf.getvalue()


def export_matrix_docx(df: pd.DataFrame) -> bytes:
    """匯出 Word 比較表 (.docx，微軟正黑體、無原始 **)。"""
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    try:
        from document_exporter import _add_markdown_runs
    except Exception:
        _add_markdown_runs = None

    doc = Document()
    normal_style = doc.styles["Normal"]
    normal_style.font.name = "微軟正黑體"
    rpr = normal_style._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), "微軟正黑體")

    doc.add_heading("多裁判結構化比較矩陣", level=1)
    table = doc.add_table(rows=1, cols=len(df.columns))
    table.style = "Table Grid"
    for idx, col in enumerate(df.columns):
        cell_p = table.rows[0].cells[idx].paragraphs[0]
        run = cell_p.add_run(str(col))
        run.bold = True

    for row in df.itertuples(index=False, name=None):
        cells = table.add_row().cells
        for idx, val in enumerate(row):
            p = cells[idx].paragraphs[0]
            raw_txt = str(val or "")
            if _add_markdown_runs is not None:
                _add_markdown_runs(p, raw_txt)
            else:
                p.add_run(raw_txt.replace("**", ""))

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def render_judgment_matrix_section(judgments: List[Dict[str, Any]], session_prefix: str = "jm_matrix") -> None:
    """在檢索結果頁渲染多裁判比較矩陣互動與匯出面板。"""
    if not judgments or len(judgments) < 2:
        return
    with st.expander("📊 多裁判結構化比較矩陣（勾選 2～8 篇並列比較與匯出）", expanded=False):
        raw_labels = [str(j.get("case_id") or j.get("case_number") or j.get("title") or f"裁判#{i+1}") for i, j in enumerate(judgments)]
        seen_counts: Dict[str, int] = {}
        options = []
        for lbl in raw_labels:
            cnt = seen_counts.get(lbl, 0) + 1
            seen_counts[lbl] = cnt
            options.append(lbl if cnt == 1 else f"{lbl} ({cnt})")
        default_sel = options[: min(5, len(options))]
        picked = st.multiselect(
            "選擇欲比較之裁判案號（2～8 篇）：",
            options=options,
            default=default_sel,
            max_selections=8,
            key=f"{session_prefix}_sel",
        )
        use_llm = st.checkbox("使用 AI 進一步萃取核心事實差異與備考重點（需 API Key）", value=False, key=f"{session_prefix}_llm")
        if st.button("📊 生成比較矩陣", key=f"{session_prefix}_gen_btn", type="primary"):
            picked_items = [j for i, j in enumerate(judgments) if options[i] in picked]
            if len(picked_items) < 2:
                st.warning("請至少選擇 2 篇裁判進行比較。")
            else:
                st.session_state[f"{session_prefix}_df"] = build_judgment_matrix_df(picked_items, use_llm=use_llm)

        df = st.session_state.get(f"{session_prefix}_df")
        if isinstance(df, pd.DataFrame) and not df.empty:
            st.dataframe(df, use_container_width=True, hide_index=True)
            d1, d2, d3 = st.columns(3)
            with d1:
                st.download_button("📥 匯出 Excel (.xlsx)", data=export_matrix_xlsx(df), file_name="judgment_matrix.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key=f"{session_prefix}_dl_xlsx", use_container_width=True)
            with d2:
                st.download_button("📥 匯出 CSV (.csv)", data=export_matrix_csv(df), file_name="judgment_matrix.csv", mime="text/csv", key=f"{session_prefix}_dl_csv", use_container_width=True)
            with d3:
                st.download_button("📥 匯出 Word (.docx)", data=export_matrix_docx(df), file_name="judgment_matrix.docx", mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document", key=f"{session_prefix}_dl_docx", use_container_width=True)
