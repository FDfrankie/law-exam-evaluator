"""Global CSS theme & reading ergonomics helpers for Streamlit UI.

Design System: Editorial Legal Research Platform (Lawsnote / Westlaw / Archival Print).
Strictly flat surfaces, serif headings, restrained judicial navy (#1B365D) and burgundy seal (#8B2635).
No gradients, no neon shadows, no hover-bounce animations.
"""

from typing import Optional
import streamlit as st

_GLOBAL_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Noto+Sans+TC:wght@400;500;600;700&family=Noto+Serif+TC:wght@600;700&display=swap');

:root {
    --paper-bg: #FAF9F6;
    --surface-bg: #FFFFFF;
    --subtle-bg: #F2EFE9;
    --ink-primary: #1C1F24;
    --ink-secondary: #5A6270;
    --ink-muted: #7B828E;
    --navy-accent: #1B365D;
    --navy-hover: #132847;
    --seal-accent: #8B2635;
    --hairline: #E4E0D8;
    --border-strong: #CFC9BE;
}

/* Base Typography & Paper Canvas */
html, body, [class*="css"] {
    font-family: "Noto Sans TC", -apple-system, BlinkMacSystemFont, "Microsoft JhengHei", sans-serif;
    color: var(--ink-primary);
    -webkit-font-smoothing: antialiased;
}

h1, h2, h3, .editorial-serif {
    font-family: "Noto Serif TC", Georgia, "PMingLiU", serif !important;
    color: var(--ink-primary) !important;
    letter-spacing: 0.01em;
}

/* Page Container Breathing Room */
.block-container {
    padding-top: 1.75rem !important;
    padding-bottom: 3.5rem !important;
    max-width: 1320px;
}

/* Flat Archival Metric Cards */
div[data-testid="stMetric"] {
    background: var(--surface-bg);
    border: 1px solid var(--hairline);
    border-top: 2px solid var(--navy-accent);
    border-radius: 4px;
    padding: 14px 16px;
    box-shadow: none;
}
div[data-testid="stMetricLabel"] {
    font-size: 0.84rem !important;
    color: var(--ink-secondary) !important;
    font-weight: 500 !important;
    letter-spacing: 0.02em;
}
div[data-testid="stMetricValue"] {
    font-size: 1.55rem !important;
    color: var(--ink-primary) !important;
    font-weight: 700 !important;
    font-variant-numeric: tabular-nums;
}

/* Editorial Underline Tabs */
.stTabs [data-baseweb="tab-list"] {
    gap: 4px;
    border-bottom: 1px solid var(--hairline);
    padding-bottom: 0;
}
.stTabs [data-baseweb="tab"] {
    border-radius: 0;
    padding: 9px 16px;
    font-size: 0.94rem;
    font-weight: 500;
    color: var(--ink-secondary);
    background-color: transparent;
    border-bottom: 2px solid transparent;
}
.stTabs [data-baseweb="tab"]:hover {
    color: var(--ink-primary);
}
.stTabs [aria-selected="true"] {
    color: var(--navy-accent) !important;
    font-weight: 600 !important;
    border-bottom: 2px solid var(--navy-accent) !important;
    background-color: transparent !important;
}

/* Clean Hairline Expanders */
.streamlit-expanderHeader {
    font-weight: 600 !important;
    font-size: 0.94rem !important;
    color: var(--ink-primary) !important;
    border-radius: 4px !important;
}
div[data-testid="stExpander"] {
    background: var(--surface-bg);
    border: 1px solid var(--hairline) !important;
    border-radius: 4px !important;
    box-shadow: none !important;
    margin-bottom: 10px;
}

/* Tactile Flat Buttons */
.stButton > button {
    border-radius: 4px !important;
    font-weight: 500 !important;
    padding: 0.46rem 1.05rem !important;
    box-shadow: none !important;
    transition: background-color 0.12s ease, border-color 0.12s ease !important;
}
.stButton > button[kind="primary"] {
    background-color: var(--navy-accent) !important;
    color: #FFFFFF !important;
    border: 1px solid var(--navy-accent) !important;
}
.stButton > button[kind="primary"]:hover {
    background-color: var(--navy-hover) !important;
    border-color: var(--navy-hover) !important;
}
.stButton > button[kind="secondary"] {
    background-color: var(--surface-bg) !important;
    color: var(--ink-primary) !important;
    border: 1px solid var(--border-strong) !important;
}
.stButton > button[kind="secondary"]:hover {
    background-color: var(--subtle-bg) !important;
    border-color: var(--navy-accent) !important;
}

/* Sidebar Editorial Rail Navigation (Left Accent Bar, Zero Gradients) */
section[data-testid="stSidebar"] {
    background-color: var(--subtle-bg) !important;
    border-right: 1px solid var(--hairline) !important;
}
div[data-testid="stSidebar"] div.stButton > button {
    text-align: left !important;
    justify-content: flex-start !important;
    border-radius: 3px !important;
    padding: 7px 11px !important;
    font-size: 0.90rem !important;
    font-weight: 500 !important;
    margin-bottom: 2px !important;
    width: 100% !important;
    box-shadow: none !important;
}
div[data-testid="stSidebar"] div.stButton > button[kind="primary"],
div[data-testid="stSidebar"] div.stButton > button[data-testid="baseButton-primary"] {
    background-color: #E7E2D8 !important;
    color: var(--navy-accent) !important;
    border: 1px solid var(--hairline) !important;
    border-left: 3px solid var(--navy-accent) !important;
    font-weight: 700 !important;
}
div[data-testid="stSidebar"] div.stButton > button[kind="secondary"],
div[data-testid="stSidebar"] div.stButton > button[data-testid="baseButton-secondary"] {
    background-color: transparent !important;
    border: 1px solid transparent !important;
    color: var(--ink-primary) !important;
}
div[data-testid="stSidebar"] div.stButton > button[kind="secondary"]:hover,
div[data-testid="stSidebar"] div.stButton > button[data-testid="baseButton-secondary"]:hover {
    background-color: rgba(27, 54, 93, 0.06) !important;
    color: var(--navy-accent) !important;
}

/* Horizontal Segmented Radio (Sharp Archival Control) */
div[data-testid="stRadio"] > div[role="radiogroup"][aria-orientation="horizontal"] > label > div:first-child {
    display: none !important;
}
div[data-testid="stRadio"] > div[role="radiogroup"][aria-orientation="horizontal"] > label {
    background: var(--surface-bg);
    padding: 4px 12px !important;
    border-radius: 4px !important;
    border: 1px solid var(--border-strong) !important;
    margin-right: 6px !important;
    cursor: pointer;
}
div[data-testid="stRadio"] > div[role="radiogroup"][aria-orientation="horizontal"] > label:hover {
    background: var(--subtle-bg);
}
div[data-testid="stRadio"] > div[role="radiogroup"][aria-orientation="horizontal"] > label:has(input:checked) {
    background: var(--navy-accent) !important;
    color: #FFFFFF !important;
    border-color: var(--navy-accent) !important;
}
div[data-testid="stRadio"] > div[role="radiogroup"][aria-orientation="horizontal"] > label:has(input:checked) p {
    color: #FFFFFF !important;
    font-weight: 600;
}

/* Quiet Hairline Alerts & Containers */
div[data-testid="stAlert"] {
    border-radius: 4px !important;
    box-shadow: none !important;
}
div[data-testid="stVerticalBlockBorderWrapper"] {
    border-radius: 4px !important;
    border-color: var(--hairline) !important;
    background-color: var(--surface-bg);
}

/* Long-form Legal Reading Ergonomics */
p, div[data-testid="stMarkdownContainer"] p, div[data-testid="stMarkdownContainer"] li, textarea, .stTextArea textarea {
    line-height: 1.75 !important;
}

/* Archival Source Inspector & Monochrome Citation Tags */
.source-inspector-card {
    background: var(--surface-bg);
    border: 1px solid var(--hairline);
    border-left: 3px solid var(--navy-accent);
    border-radius: 4px;
    padding: 14px 16px;
}
.source-pill-statute {
    display: inline-block;
    background: #F4F6F9;
    color: #1B365D;
    border: 1px solid #C5D1E0;
    border-radius: 3px;
    padding: 1px 8px;
    font-size: 0.78rem;
    font-weight: 600;
}
.source-pill-case {
    display: inline-block;
    background: #F9F5F5;
    color: #8B2635;
    border: 1px solid #DEC4C8;
    border-radius: 3px;
    padding: 1px 8px;
    font-size: 0.78rem;
    font-weight: 600;
}
.source-pill-note {
    display: inline-block;
    background: #F5F3EE;
    color: #4A463D;
    border: 1px solid #D6D0C4;
    border-radius: 3px;
    padding: 1px 8px;
    font-size: 0.78rem;
    font-weight: 600;
}
</style>
"""


def inject_global_styles() -> None:
    """Inject global editorial legal CSS styling once per Streamlit render."""
    st.markdown(_GLOBAL_CSS, unsafe_allow_html=True)


def inject_reading_font_size(font_size: Optional[str] = None) -> None:
    """Inject dynamic reading font size CSS when larger than 16px default."""
    cur_fs = font_size if font_size is not None else st.session_state.get("reading_font_size", "16px")
    if cur_fs not in ("16px", "18px", "20px"):
        cur_fs = "16px"
    if cur_fs != "16px":
        st.markdown(
            f"""<style>
p, div[data-testid="stMarkdownContainer"] p, div[data-testid="stMarkdownContainer"] li, textarea, .stTextArea textarea {{
    font-size: {cur_fs} !important;
}}
</style>""",
            unsafe_allow_html=True,
        )
