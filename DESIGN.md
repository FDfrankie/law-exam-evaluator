# LawExamData Design System (`code/DESIGN.md`)

Benchmarked against **Harvey AI**, **Perplexity AI**, **Lawsnote AI**, and **Linear** for institutional legal authority, long-form reading ergonomics, and zero AI-slop aesthetics.

## 1. Color Tokens (`ui/styles.py` & `.streamlit/config.toml`)

| Token | Hex | Role |
|---|---|---|
| `--ink-obsidian` | `#0F0E0D` | Dark-ink masthead canvas, primary serif display contrast |
| `--paper-bg` | `#FAF9F6` | Main warm alabaster reading canvas |
| `--surface-bg` | `#FFFFFF` | Flat card & input surface |
| `--surface-stone` | `#F3F1EC` | Sidebar rail, table headers, subtle elevation |
| `--ink-primary` | `#1F1E1B` | Primary reading ink |
| `--ink-secondary` | `#5C5852` | Labels, metadata, subtitles |
| `--navy-accent` | `#1B365D` | Primary actions, active tabs, focus rings, statute pills |
| `--seal-accent` | `#8B2635` | Case-law pills, reversals, legal warnings |
| `--hairline` | `#E6E2DA` | 1px card, table, and section dividers |
| `--border-strong` | `#CEC8BC` | Form inputs and secondary button outlines |

## 2. Typography Scale
- **Display / Headings**: `Noto Serif TC`, Georgia, serif (`h1` 1.85rem, `h2` 1.38rem, `h3` 1.12rem, tight `-0.01em` tracking).
- **UI & Long-Form Legal Reading**: `Noto Sans TC`, system-ui, sans-serif (`line-height: 1.78`, `font-variant-numeric: tabular-nums`).
- **Citations, Case Numbers & Code**: `JetBrains Mono`, monospace (used in `.source-pill-statute`, `.source-pill-case`, brand metadata).

## 3. Component Standards
- **Chrome**: Hide Streamlit rainbow bar (`[data-testid="stDecoration"] { display: none; }`); blend top header into `#FAF9F6`.
- **Masthead & Quick Launcher**: Warm obsidian `#0F0E0D` masthead with CSS live status dot + 4-button Quick Workflow Launcher directly beneath.
- **Inputs & Chat**: `1px solid #CEC8BC` borders, `5px`–`7px` radius, `#1B365D` focus ring (never default red focus glow).
- **Legal Blockquotes**: Warm `#F7F5F0` background with `3px solid #1B365D` left rule.

## 4. Prohibited Patterns (Enforced by `test_71`, `test_72`, `test_73`)
- NO `linear-gradient(...)` anywhere in `ui/styles.py`, `ui/components.py`, or `app.py`.
- NO neon SaaS blues (`#2563eb`, `#1d4ed8`, `#3b82f6`).
- NO `st.balloons()`, `st.snow()`, glowing `box-shadow`, or `translateY` hover-bounce animations.
- NO noisy emojis in timer widgets (`ui/components.py`) or masthead status chips.
