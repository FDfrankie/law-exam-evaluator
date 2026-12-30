---
name: lawexamdata-ui-design-system
description: Visual design tokens, Streamlit CSS rules, and layout invariants for LawExamData UI edits (Harvey AI x Perplexity x Lawsnote AI x Linear).
---

# LawExamData UI Design System Skill

1. Reference `code/DESIGN.md` for all hex tokens (`#0F0E0D`, `#FAF9F6`, `#F3F1EC`, `#1B365D`, `#8B2635`, `#E6E2DA`).
2. Keep all global CSS centralized in `ui/styles.py` and reusable HTML/JS widgets in `ui/components.py`.
3. Never introduce `linear-gradient`, neon blues (`#2563eb`, `#1d4ed8`, `#3b82f6`), `st.balloons()`, `box-shadow` glow, or nested `st.expander`.
4. Preserve the 4 sidebar group labels and `sidebar_nav_slot_0..10` keys (`test_49`).
5. Validate after every UI change with `test_49`, `test_64`, `test_71`, `test_72`, and `test_73`.
