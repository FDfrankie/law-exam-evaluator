"""Global CSS theme & reading ergonomics helpers for Streamlit UI.

Design System: Legal AI Research Workspace (Harvey AI x Perplexity x Lawsnote AI x Linear).
- Warm near-black (#0F0E0D) editorial masthead & authority accents paired with warm alabaster (#FAF9F6) paper canvas.
- Restrained Judicial Navy (#1B365D) primary actions & Burgundy Seal (#8B2635) case-law accents.
- Noto Serif TC display headings + Noto Sans TC interface/reading + JetBrains Mono citations/numbers.
- Zero gradients, zero drop shadows, zero hover-bounce animations, hidden default Streamlit chrome clutter.
"""

from typing import Optional
import streamlit as st

_GLOBAL_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;500;600&family=Noto+Sans+TC:wght@400;500;600;700&family=Noto+Serif+TC:wght@600;700&display=swap');

:root {
    --ink-obsidian: #0F0E0D;
    --ink-charcoal: #22201D;
    --paper-bg: #FAF9F6;
    --surface-bg: #FFFFFF;
    --surface-stone: #F3F1EC;
    --surface-warm: #EAE6DE;
    --ink-primary: #1F1E1B;
    --ink-secondary: #5C5852;
    --ink-muted: #858078;
    --navy-accent: #1B365D;
    --navy-hover: #122645;
    --seal-accent: #8B2635;
    --live-green: #1E6B45;
    --hairline: #E6E2DA;
    --border-strong: #CEC8BC;
    --radius-xs: 3px;
    --radius-sm: 5px;
    --radius-md: 7px;
}

/* Hide default Streamlit rainbow bar & blend top header into alabaster canvas */
div[data-testid="stDecoration"] {
    display: none !important;
}
header[data-testid="stHeader"] {
    background-color: rgba(250, 249, 246, 0.92) !important;
    border-bottom: 1px solid var(--hairline) !important;
    backdrop-filter: blur(6px);
}

/* Base Typography & Paper Canvas */
html, body, [class*="css"] {
    font-family: "Noto Sans TC", -apple-system, BlinkMacSystemFont, "Microsoft JhengHei", sans-serif;
    color: var(--ink-primary);
    -webkit-font-smoothing: antialiased;
    -moz-osx-font-smoothing: grayscale;
}

h1, h2, h3, .editorial-serif {
    font-family: "Noto Serif TC", Georgia, "PMingLiU", serif !important;
    color: var(--ink-obsidian) !important;
    letter-spacing: -0.01em;
}
h1 { font-size: 1.85rem !important; font-weight: 700 !important; line-height: 1.28 !important; }
h2 { font-size: 1.38rem !important; font-weight: 700 !important; line-height: 1.35 !important; }
h3 { font-size: 1.12rem !important; font-weight: 600 !important; line-height: 1.4 !important; }

code, pre, .legal-mono {
    font-family: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace !important;
}

/* Page Container Breathing Room (Harvey / Perplexity measure) */
.block-container {
    padding-top: 2.25rem !important;
    padding-bottom: 4rem !important;
    padding-left: 2.25rem !important;
    padding-right: 2.25rem !important;
    max-width: 1280px;
}

/* Editorial Dividers */
hr, div[data-testid="stDivider"] {
    border-color: var(--hairline) !important;
    margin: 1.15rem 0 !important;
}

/* Harvey-style Dark Ink Editorial Masthead */
.law-masthead {
    background: var(--ink-obsidian);
    color: #FAFAF9;
    border-radius: var(--radius-md);
    padding: 26px 32px 24px 32px;
    margin-bottom: 22px;
    border: 1px solid #262420;
}
.law-masthead-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 10px;
    padding-bottom: 14px;
    margin-bottom: 16px;
    border-bottom: 1px solid #2B2925;
    font-size: 0.74rem;
    letter-spacing: 0.12em;
    text-transform: uppercase;
    color: #A6A198;
}
.law-masthead-brand {
    font-family: "JetBrains Mono", monospace;
    font-weight: 600;
    color: #E6E2DA;
}
.law-masthead-status {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    font-family: "Noto Sans TC", sans-serif;
    letter-spacing: 0.02em;
    text-transform: none;
    color: #D8D3C9;
    font-weight: 500;
}
.status-dot-live {
    display: inline-block;
    width: 7px;
    height: 7px;
    border-radius: 999px;
    background-color: #34A867;
    flex-shrink: 0;
}
.status-dot-warn {
    display: inline-block;
    width: 7px;
    height: 7px;
    border-radius: 999px;
    background-color: #D9822B;
    flex-shrink: 0;
}
.law-masthead h1 {
    font-family: "Noto Serif TC", Georgia, serif !important;
    color: #FAFAF9 !important;
    font-size: 1.92rem !important;
    font-weight: 700 !important;
    line-height: 1.28 !important;
    margin: 0 0 10px 0 !important;
    letter-spacing: 0.01em !important;
}
.law-masthead-sub {
    color: #B8B3AA;
    font-size: 0.94rem;
    line-height: 1.68;
    margin: 0 0 18px 0;
    max-width: 820px;
}
.law-masthead-pills {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
}
.law-masthead-pill {
    display: inline-flex;
    align-items: center;
    background: #1B1917;
    border: 1px solid #33302B;
    color: #D6D1C7;
    padding: 3px 10px;
    border-radius: var(--radius-xs);
    font-size: 0.78rem;
    font-weight: 500;
    letter-spacing: 0.01em;
}

/* Sidebar Brand Lockup */
.sidebar-brand-box {
    padding: 4px 2px 12px 2px;
    margin-bottom: 10px;
    border-bottom: 1px solid var(--hairline);
}
.sidebar-wordmark {
    font-family: "Noto Serif TC", Georgia, serif;
    font-size: 1.18rem;
    font-weight: 700;
    color: var(--ink-obsidian);
    letter-spacing: 0.02em;
    line-height: 1.25;
}
.sidebar-tagline {
    font-family: "JetBrains Mono", monospace;
    font-size: 0.68rem;
    letter-spacing: 0.1em;
    text-transform: uppercase;
    color: var(--ink-muted);
    margin-top: 2px;
}
.sidebar-db-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    margin-top: 9px;
    padding: 4px 9px;
    background: var(--surface-bg);
    border: 1px solid var(--hairline);
    border-radius: var(--radius-xs);
    font-size: 0.76rem;
    color: var(--ink-secondary);
    font-weight: 500;
    font-variant-numeric: tabular-nums;
}

/* Flat Archival Metric Cards (Linear x Harvey precision) */
div[data-testid="stMetric"] {
    background: var(--surface-bg);
    border: 1px solid var(--hairline);
    border-top: 2px solid var(--ink-obsidian);
    border-radius: var(--radius-sm);
    padding: 14px 16px;
    box-shadow: none;
    transition: border-color 0.12s ease;
}
div[data-testid="stMetric"]:hover {
    border-color: var(--border-strong);
    border-top-color: var(--navy-accent);
}
div[data-testid="stMetricLabel"] {
    font-size: 0.80rem !important;
    color: var(--ink-secondary) !important;
    font-weight: 500 !important;
    letter-spacing: 0.03em;
}
div[data-testid="stMetricValue"] {
    font-size: 1.52rem !important;
    color: var(--ink-obsidian) !important;
    font-weight: 700 !important;
    font-variant-numeric: tabular-nums;
}

/* Editorial Underline Tabs */
.stTabs [data-baseweb="tab-list"] {
    gap: 6px;
    border-bottom: 1px solid var(--hairline);
    padding-bottom: 0;
}
.stTabs [data-baseweb="tab"] {
    border-radius: 0;
    padding: 9px 14px;
    font-size: 0.91rem;
    font-weight: 500;
    color: var(--ink-secondary);
    background-color: transparent;
    border-bottom: 2px solid transparent;
    transition: color 0.12s ease;
}
.stTabs [data-baseweb="tab"]:hover {
    color: var(--ink-obsidian);
}
.stTabs [aria-selected="true"] {
    color: var(--ink-obsidian) !important;
    font-weight: 600 !important;
    border-bottom: 2px solid var(--navy-accent) !important;
    background-color: transparent !important;
}

/* Clean Hairline Expanders */
.streamlit-expanderHeader,
div[data-testid="stExpander"] summary {
    font-weight: 600 !important;
    font-size: 0.92rem !important;
    color: var(--ink-primary) !important;
    border-radius: var(--radius-sm) !important;
}
div[data-testid="stExpander"] {
    background: var(--surface-bg);
    border: 1px solid var(--hairline) !important;
    border-radius: var(--radius-sm) !important;
    box-shadow: none !important;
    margin-bottom: 10px;
}

/* Refined Form Inputs, Textareas, Selectboxes & Chat Input (Zero Default Red Focus) */
div[data-baseweb="input"],
div[data-baseweb="base-input"],
div[data-baseweb="textarea"],
div[data-baseweb="select"] > div {
    background-color: var(--surface-bg) !important;
    border: 1px solid var(--border-strong) !important;
    border-radius: var(--radius-sm) !important;
    box-shadow: none !important;
    transition: border-color 0.12s ease, box-shadow 0.12s ease !important;
}
div[data-baseweb="input"]:focus-within,
div[data-baseweb="base-input"]:focus-within,
div[data-baseweb="textarea"]:focus-within,
div[data-baseweb="select"] > div:focus-within {
    border-color: var(--navy-accent) !important;
    box-shadow: 0 0 0 2px rgba(27, 54, 93, 0.12) !important;
}
div[data-testid="stChatInput"] > div {
    background-color: var(--surface-bg) !important;
    border: 1px solid var(--border-strong) !important;
    border-radius: var(--radius-md) !important;
}
div[data-testid="stChatInput"] > div:focus-within {
    border-color: var(--navy-accent) !important;
    box-shadow: 0 0 0 2px rgba(27, 54, 93, 0.12) !important;
}

/* File Uploader Archival Dropzone */
section[data-testid="stFileUploaderDropzone"] {
    background-color: var(--paper-bg) !important;
    border: 1.5px dashed var(--border-strong) !important;
    border-radius: var(--radius-md) !important;
}
section[data-testid="stFileUploaderDropzone"]:hover {
    background-color: var(--surface-stone) !important;
    border-color: var(--navy-accent) !important;
}

/* Tactile Flat Buttons (Harvey x Linear) */
.stButton > button,
.stDownloadButton > button {
    border-radius: var(--radius-sm) !important;
    font-weight: 500 !important;
    font-size: 0.89rem !important;
    padding: 0.48rem 1.05rem !important;
    box-shadow: none !important;
    transition: background-color 0.12s ease, border-color 0.12s ease, color 0.12s ease !important;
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
.stButton > button[kind="secondary"],
.stDownloadButton > button {
    background-color: var(--surface-bg) !important;
    color: var(--ink-primary) !important;
    border: 1px solid var(--border-strong) !important;
}
.stButton > button[kind="secondary"]:hover,
.stDownloadButton > button:hover {
    background-color: var(--surface-stone) !important;
    border-color: var(--ink-obsidian) !important;
    color: var(--ink-obsidian) !important;
}

/* Sidebar Editorial Rail Navigation */
section[data-testid="stSidebar"] {
    background-color: var(--surface-stone) !important;
    border-right: 1px solid var(--hairline) !important;
}
section[data-testid="stSidebar"] .stCaption {
    font-size: 0.74rem !important;
    font-weight: 600 !important;
    letter-spacing: 0.05em !important;
    color: var(--ink-muted) !important;
    margin-top: 10px !important;
    margin-bottom: 3px !important;
}
div[data-testid="stSidebar"] div.stButton > button {
    text-align: left !important;
    justify-content: flex-start !important;
    border-radius: var(--radius-xs) !important;
    padding: 7px 10px !important;
    font-size: 0.88rem !important;
    font-weight: 500 !important;
    margin-bottom: 2px !important;
    width: 100% !important;
    box-shadow: none !important;
}
div[data-testid="stSidebar"] div.stButton > button[kind="primary"],
div[data-testid="stSidebar"] div.stButton > button[data-testid="baseButton-primary"] {
    background-color: var(--surface-bg) !important;
    color: var(--ink-obsidian) !important;
    border: 1px solid var(--border-strong) !important;
    border-left: 3px solid var(--navy-accent) !important;
    font-weight: 600 !important;
}
div[data-testid="stSidebar"] div.stButton > button[kind="secondary"],
div[data-testid="stSidebar"] div.stButton > button[data-testid="baseButton-secondary"] {
    background-color: transparent !important;
    border: 1px solid transparent !important;
    color: var(--ink-primary) !important;
}
div[data-testid="stSidebar"] div.stButton > button[kind="secondary"]:hover,
div[data-testid="stSidebar"] div.stButton > button[data-testid="baseButton-secondary"]:hover {
    background-color: rgba(15, 14, 13, 0.05) !important;
    color: var(--ink-obsidian) !important;
}

/* Horizontal Segmented Radio (Sharp Archival Control) */
div[data-testid="stRadio"] > div[role="radiogroup"][aria-orientation="horizontal"] > label > div:first-child {
    display: none !important;
}
div[data-testid="stRadio"] > div[role="radiogroup"][aria-orientation="horizontal"] > label {
    background: var(--surface-bg);
    padding: 5px 12px !important;
    border-radius: var(--radius-xs) !important;
    border: 1px solid var(--border-strong) !important;
    margin-right: 6px !important;
    cursor: pointer;
    transition: background-color 0.12s ease, border-color 0.12s ease;
}
div[data-testid="stRadio"] > div[role="radiogroup"][aria-orientation="horizontal"] > label:hover {
    background: var(--surface-stone);
}
div[data-testid="stRadio"] > div[role="radiogroup"][aria-orientation="horizontal"] > label:has(input:checked) {
    background: var(--ink-obsidian) !important;
    color: #FFFFFF !important;
    border-color: var(--ink-obsidian) !important;
}
div[data-testid="stRadio"] > div[role="radiogroup"][aria-orientation="horizontal"] > label:has(input:checked) p {
    color: #FFFFFF !important;
    font-weight: 600;
}

/* Perplexity-style Legal Research Chat & Containers */
div[data-testid="stChatMessage"] {
    background-color: var(--surface-bg) !important;
    border: 1px solid var(--hairline) !important;
    border-radius: var(--radius-md) !important;
    padding: 14px 18px !important;
    margin-bottom: 10px !important;
}
div[data-testid="stAlert"] {
    border-radius: var(--radius-sm) !important;
    box-shadow: none !important;
    border-width: 1px !important;
}
div[data-testid="stVerticalBlockBorderWrapper"] {
    border-radius: var(--radius-md) !important;
    border-color: var(--hairline) !important;
    background-color: var(--surface-bg);
}

/* Long-form Legal Reading Ergonomics & Statutory Blockquotes */
p, div[data-testid="stMarkdownContainer"] p, div[data-testid="stMarkdownContainer"] li, textarea, .stTextArea textarea {
    line-height: 1.78 !important;
}
div[data-testid="stMarkdownContainer"] blockquote {
    background: #F7F5F0;
    border-left: 3px solid var(--navy-accent);
    margin: 12px 0;
    padding: 10px 16px;
    border-radius: 0 var(--radius-xs) var(--radius-xs) 0;
    color: var(--ink-primary);
}
div[data-testid="stMarkdownContainer"] table {
    width: 100%;
    border-collapse: collapse;
    font-size: 0.90rem;
    font-variant-numeric: tabular-nums;
    margin: 12px 0;
}
div[data-testid="stMarkdownContainer"] th {
    background: var(--surface-stone);
    color: var(--ink-obsidian);
    font-weight: 600;
    text-align: left;
    padding: 8px 12px;
    border-bottom: 1.5px solid var(--border-strong);
}
div[data-testid="stMarkdownContainer"] td {
    padding: 8px 12px;
    border-bottom: 1px solid var(--hairline);
}
div[data-testid="stMarkdownContainer"] tr:hover td {
    background: var(--paper-bg);
}

/* Archival Source Inspector & Authority Citation Pills (Lawsnote / Lexis+ AI style) */
.source-inspector-card {
    background: var(--surface-bg);
    border: 1px solid var(--hairline);
    border-left: 3px solid var(--navy-accent);
    border-radius: var(--radius-sm);
    padding: 14px 16px;
}
.source-pill-statute {
    display: inline-block;
    background: #F4F6F9;
    color: #1B365D;
    border: 1px solid #C5D1E0;
    border-radius: var(--radius-xs);
    padding: 1px 8px;
    font-size: 0.78rem;
    font-weight: 600;
    font-family: "JetBrains Mono", "Noto Sans TC", monospace;
}
.source-pill-case {
    display: inline-block;
    background: #F9F5F5;
    color: #8B2635;
    border: 1px solid #DEC4C8;
    border-radius: var(--radius-xs);
    padding: 1px 8px;
    font-size: 0.78rem;
    font-weight: 600;
    font-family: "JetBrains Mono", "Noto Sans TC", monospace;
}
.source-pill-note {
    display: inline-block;
    background: #F5F3EE;
    color: #4A463D;
    border: 1px solid #D6D0C4;
    border-radius: var(--radius-xs);
    padding: 1px 8px;
    font-size: 0.78rem;
    font-weight: 600;
}

/* Pocket Six Codes (小六法) Collapsible Accordion & Cross-Reference System */
div[data-testid="stExpander"] details {
    border-radius: var(--radius-sm) !important;
    transition: border-color 0.14s ease;
}
div[data-testid="stExpander"] details > summary {
    padding: 9px 14px !important;
    background: var(--surface-bg);
    transition: background-color 0.12s ease;
}
div[data-testid="stExpander"] details > summary:hover {
    background: #F7F5F0 !important;
}
div[data-testid="stExpander"] details[open] {
    border-left: 3px solid var(--navy-accent) !important;
}
div[data-testid="stExpander"] details[open] > summary {
    background: #F7F5F0 !important;
    border-bottom: 1px solid var(--hairline) !important;
    color: var(--ink-obsidian) !important;
}
.pocket-code-card {
    background: var(--surface-bg);
    border: 1px solid var(--hairline);
    border-left: 3px solid var(--ink-obsidian);
    border-radius: var(--radius-sm);
    padding: 16px 20px;
    margin: 8px 0 12px 0;
}
.xref-pill {
    display: inline-block;
    background: #F4F6F9;
    color: #1B365D;
    border: 1px solid #C5D1E0;
    border-radius: var(--radius-xs);
    padding: 2px 9px;
    margin: 2px 4px 2px 0;
    font-size: 0.80rem;
    font-weight: 600;
    font-family: "JetBrains Mono", "Noto Sans TC", monospace;
}
.eval-upgrade-box {
    background: #F7F5F0;
    border: 1px solid var(--hairline);
    border-left: 3px solid var(--live-green);
    border-radius: var(--radius-sm);
    padding: 12px 16px;
    margin-bottom: 10px;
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
