# RBI Circulars Chatbot — Master Issues, Findings, Solutions & Test Log

**Purpose:** Single persistent project record tracking daily discovered issues, empirical findings, engineered solutions, and verification test cases across all pipeline stages. Every daily update is appended chronologically below.

---

## [2026-11-30] Phase 1 Ingestion & Initial 5-Circular Preprocessing Audit

**Audited Scope:** 694 Scoped Circulars (605 Active HTML + 89 Withdrawn 2025–2026)  
*(Consolidated from initial daily log `issues/ISSUES_2026-11-30.md`)*

### Summary Table of Open Issues (`2026-11-30`)

| Issue ID | Severity | Component | Affected Circulars | Status |
| :--- | :--- | :--- | :--- | :--- |
| **ISS-01** | **CRITICAL** | `text_cleaner.py` (PDF Extractor) | **73 Active PDFs** + Withdrawn PDFs (`12815`) | Solution Researched (`p.filter()` / `dict`) |
| **ISS-02** | **HIGH** | `text_cleaner.py` (PDF Table Extractor) | **24 PDF-Heavy Circulars** (`12815` Basel III) | Solution Researched (`pdfplumber` + Agent) |
| **ISS-03** | **HIGH** | `source_router.py` & `run_preprocessing.py` | ~**12–14 Circulars** (`13730`, `12816`, `12808`) | Open (Split Cover vs Annex strategy) |
| **ISS-04** | **HIGH** | `image_extractor.py` & `text_cleaner.py` | **11 HTML Circulars** (`superseded` notices, `13307`) | Open |
| **ISS-05** | **MEDIUM-HIGH** | `text_cleaner.py` (`table.td` scope) | **18 HTML Circulars** (`13307`, `13232`, `12908`) | Open |
| **ISS-06** | **MEDIUM** | `table_extractor.py` (Multi-row Headers) | **118 Complex Merged Tables** (`13065`, `13744`, `13549`) | Solution Designed (Complex Table Agent) |
| **ISS-07** | **MEDIUM** | `image_extractor.py` (PDF Embedded Images) | ~**15 PDF-Heavy Circulars** (`12876` = 26 PDF imgs) | Open |
| **ISS-08** | **MEDIUM** | `table_extractor.py` & `text_cleaner.py` | **5 Withdrawn Outliers** (`12985`, `13037`, `13035`, `13009`, `10563`) | Open |
| **ISS-09** | **OPERATIONAL** | `agent_router.py` | All image & complex table docs | Pending LLM Key + Agent Implementation |
| **ISS-10** | **OPERATIONAL** | `.env` & `pg_loader.py` | All preprocessed records | Pending PostgreSQL Setup |

### Key Details Recorded on `2026-11-30`
1. **ISS-01 (PDF Diagonal `"Withdrawn"` Text Stamp):** `notification_12815.pdf` Page 3 holds `'Withdrawn'` as an `Arial 28pt` `#FF0000` span rotated 45° (`dir=(0.707, -0.707)`) at `y0=335.4`. Naive `get_text("blocks")` injected `"Withdrawn"` mid-paragraph/mid-TOC.
2. **ISS-02 (PDF Tables Flattened as Prose):** `extract_clean_pdf_text()` used `get_text("blocks")` instead of grid detection. Empirical test on `12815` Page 3 proved `PyMuPDF.find_tables()` split `'7.3.2'` into `'7 3 2\n. .'`, whereas **`pdfplumber.extract_tables()` with a rotated/red character `p.filter()`** stripped every watermark letter (`W/i/t/h/d/r/a/w/n`) and returned exact `'7.3.2'` and `'8.1 | Introduction'` cells cleanly.
3. **ISS-03 (HTML-PDF Duplication):** Circulars with full HTML + PDF annexes (e.g., `active_13730`: `92,431` HTML chars vs `159,515` PDF chars) duplicated main body clauses when routed through `HTML_COVER_PLUS_PDF`. Fix: separate true short cover letters (`<= 6,000` HTML chars like `12815`) from full-HTML circulars with annexures.
4. **ISS-04 & ISS-05 (`superseded` Watermarks & Red `<p>` Banners):** `notification_13307.html` carries `superseded06082026.jpg` CSS background + `[These directions have been superseded by ...]` in `tableheader` + `<span id="2769">` red text above `table.td`.
5. **ISS-07 & ISS-08 (PDF Images & Structural Outliers):** 4 withdrawn HTMLs lack `table.td`; `withdrawn_10563` has 4-level nested tables; PDFs like `12876` contain 26 embedded PDF images.

---

## [2026-12-01] Complex Table Agent vs. Deterministic Extraction — Deep Research, Findings & Test Plan

**Research Scope:** All **693 scoped HTML files** (`605` Active + `88` Withdrawn 2025–2026) + Sample PDF Tables  
**Goal:** Use an **Agent ONLY for Complex Tables**, keeping the fast **Manual/Deterministic** approach for simple tables, with strict anti-hallucination guardrails and validation test cases before moving to the next pipeline step.

### 1. Empirical Audit Findings (Real Numbers Across All 693 HTML Circulars)
Scanning every real content table (excluding outer `class="td"` layout wrappers) revealed **463 content tables**:
- **306 tables (66.1%) — Strictly Flat (`rowspan=1, colspan=1`):** Completely uniform grids (e.g., `active_13752` Repeal Table, standard TOCs).
- **39 tables (8.4%) — Title-Only `colspan` on Row 0 (`len(cells) == 1`):** Only the top title banner spans full width (e.g., `active_13730_tbl_01` `Table 1`), while all data rows underneath are flat.
  - **Combined Simple Tables Handled Manually/Deterministically:** **`345 / 463` (`74.5%`)** — handled in `< 1 ms` with **0 LLM cost** and **100% verbatim fidelity**.
- **118 tables (25.5%) — Truly Complex Merged Tables (`rowspan > 1` or multi-row/internal `colspan > 1`):**
  - Examples verified in corpus:
    - `active_12822` & `withdrawn_12822`: Up to `24` spanned cells (`max_rowspan=4`, `max_colspan=8`), nested multi-row accounting headers (`(Rs. in Crore up to two decimals)` $\rightarrow$ `Particulars`).
    - `active_13744`: `Table 8` (Basel Business Indicator mapping) combining vertical `rowspan=4` category labels with horizontal `colspan=2` descriptions.
    - `active_13549` & `active_13547`: BEA DEA reporting proformas with `colspan=3` grouped sub-headers, `rowspan=4` blank fill-in rows, and cross-column `Not Applicable` rows.
    - `withdrawn_13065_tbl_02`: Multi-row stacked matrix header (`NNPA ratio` $\rightarrow$ `Zero | <3% | 3% to <5% | 5% to <7%`).
    - `active_13307`: `Table 1: Generation of UTI` containing conditional section headers (`A.` / `B.`) nested inside a column sharing `rowspan=4` (`4) CCIL-TR.`) plus footnote superscript `1`.
  - **Deduplication Finding:** Overlapping circulars across Active & Withdrawn (61 shared IDs, e.g., `active_12822` and `withdrawn_12822`) contain byte-identical tables. Caching Agent responses by **`sha256(clean_semantic_table_html)`** cuts duplicate Agent calls automatically.

### 2. Why Deterministic-Only Fails on Complex Tables & How the Agent Solves It

| Failure Mode on Complex RBI Tables | Why Manual Python Struggles | How the Complex Table Agent Solves It |
| :--- | :--- | :--- |
| **Multi-row stacked column headers** (`13065`, `13549`) | Cannot reliably tell where stacked headers end and data rows begin (`NNPA ratio` vs `Zero` vs `Range...`). | Unifies multi-row headers into canonical flat keys (`NNPA ratio - Zero`) and generates valid `JSONB` row objects. |
| **Conditional section sub-rows inside columns** (`13307`) | Treats sub-heading rows (`A. If foreign jurisdiction...`) as awkward blank cells or misaligned data rows. | Explicitly nests the condition (`foreign_timeline_condition`) cleanly into structured rows and plain-English summary. |
| **Proforma forms with blank fill-in cells** (`13549`) | Repeats/misaligns blank reporting boxes (`rowspan=4`). | Distinguishes blank reporting input templates (`""`) from inherited parent category labels (`Domestic Fraudulent EBTs`). |
| **Inline footnotes (`1`, `*`) & units (`₹ in Crore`)** | Loses connection between table title/unit or footnote `<p class="footnote">` outside the `<table>`. | Receives surrounding `circular_title`, preceding paragraph, and footnotes; binds footnotes directly to target rows/columns. |

### 3. Architecture & Safeguards for Next Implementation (`COMPLEX_AGENT` Pipeline)
1. **Strict Complexity Router (`classify_table_complexity()`):**
   - `SIMPLE_DETERMINISTIC`: zero spans OR only Row 0 caption span (`len(row0_cells) == 1 and rs == 1`).
   - `COMPLEX_AGENT`: any `rowspan > 1`, any `colspan > 1` below Row 0, multiple `<tr class="head">` rows, embedded footnotes, or complex/borderless PDF grids.
2. **Compact Clean Input Payload to Agent (Low Token Cost):**
   - Send clean semantic HTML (`rowspan`/`colspan` + `<a>` links, stripped of visual `width/border/valign` noise) + deterministic 2D unfolded draft grid + `circular_title` + `preceding_text` + trailing footnotes.
3. **Strict Structured JSON Output Contract:**
   - Must return: `table_title`, `normalized_headers` (unique flat column names), `structured_rows` (list of `{col: val}`), `clean_markdown` (Markdown table + footnote bullets), and `regulatory_summary` (2–4 sentence summary for RAG search).
   - **Also keep original `table_html`** (exact semantic HTML `<table>` preserving `rowspan`/`colspan`) inside PostgreSQL `circular_tables` for 100% lossless UI rendering.
4. **Anti-Hallucination Verification Gate (`validate_agent_table()`):**
   - Extract every numeric token, percentage, and rupee amount (`\d+(?:\.\d+)?%?`) from raw HTML cells vs. Agent `structured_rows` & `clean_markdown`.
   - If any number is altered or missing, or row count mismatches $\rightarrow$ **reject Agent table edits**, log `AGENT_VALIDATION_FAILED` in checkpoints, and safely fall back to the verified deterministic 2D unfolded grid + `table_html`.
5. **Hash Caching:** Key cache (`data/processed/checkpoints/table_agent_cache.json`) by `sha256(clean_semantic_html)` so identical tables across Active/Withdrawn overlaps (`12822`, `13549`/`13547`) run once and resume cleanly after interruptions.

### 4. Validation Test Cases (Must Pass Before Moving to Next Step)

| Test Case ID | Circular & Table | Routing Expected | Validation Assertion / Acceptance Criteria |
| :--- | :--- | :--- | :--- |
| **TC-01** | `active_13752_tbl_02` (Repeal table) | `SIMPLE_DETERMINISTIC` | 0 Agent calls; 4 cols (`No.`, `Circular number`, `Date`, `Subject`); both RBI URLs preserved verbatim. |
| **TC-02** | `active_13730_tbl_01` (`Table 1` title span) | `SIMPLE_DETERMINISTIC` | Recognizes Row-0-only title `colspan=4`; 0 Agent calls; lifts `**Table 1**` above `Instrument \| Mi \| Si \| Ei`. |
| **TC-03** | `withdrawn_13065_tbl_02` (Dividend matrix) | `COMPLEX_AGENT` | Collapses multi-row headers (`NNPA ratio - Zero`, `NNPA ratio - 3% to <5%`, etc.); preserves `40`, `35`, `25`, `15`, `10`, `5`, `NIL` 100%. |
| **TC-04** | `active_13307_tbl_01` (UTI generation waterfall) | `COMPLEX_AGENT` | Preserves nested `A.`/`B.` foreign jurisdiction conditions under `rowspan=4` (`4) CCIL-TR.`); binds `FN1` footnote to column/row. |
| **TC-05** | `active_13744_tbl_01` (`Table 8` BI mapping) & `active_13549_tbl_01` (DEA template) | `COMPLEX_AGENT` | Unfolds `Interest, lease and dividend Component` (`rowspan=4`) & `colspan=2` descriptions; preserves blank fill-in form rows accurately without hallucinating numbers. |
| **TC-06** | `active_12822` + `withdrawn_12822` (24 spans) | `COMPLEX_AGENT` + Cache | Agent executes once on `active_12822`; `withdrawn_12822` hits `sha256` cache (`0 ms`, `0` API calls). |
| **TC-07** | `active_12815` PDF Page 3 TOC | `PDF_FILTER` + `pdfplumber` | Strips rotated red `Withdrawn` text before extraction; `7.3.2` and `8.1` stay intact without `'W/i/t/h/d/r/a/w/n'` splits. |
