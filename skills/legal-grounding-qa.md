---
name: lawexamdata-legal-grounding-qa
description: Taiwan statutory accuracy, case citation anti-hallucination verification, and DOCX/PDF export invariants for LawExamData.
---

# LawExamData Legal Grounding & Citation Skill

1. Never hardcode or seed unverified case citations or statutory amendments.
2. Respect `test_2` anti-hallucination guards: e.g., `111憲判1` is forced blood-draw testing (never co-locate with `強制道歉`/`強制登報道歉`), and `108台上大1719` is never co-located with `借名登記`.
3. Route all citation authenticity checks through `case_citation_verifier.py` and statutory lookups through `six_codes_engine.py` with strict article boundary matching (`test_43`).
4. Ensure all Word `.docx` exporters (`judgment_summarizer.py`, `document_exporter.py`, `views/bookmarks_helper.py`) explicitly bind `w:eastAsia` CJK font XML (`test_45`, `test_55`).
5. Preserve exact actuarial formulas (`test_5`, `test_38`, `test_42`, `funeral_compensation` in `test_71`).
