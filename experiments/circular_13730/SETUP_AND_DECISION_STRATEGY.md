# Circular `13730` Validation, Decision-Making Strategy & Manual Setup Guide

This document is your single end-to-end reference inside `experiments/circular_13730/` covering:
1. Completeness Audit of Circular `13730` (HTML vs 83-Page PDF)
2. Cheap-to-Expensive Extraction Decision-Making Strategy (HTML-First + PDF Fallback)
3. Honest AI-Engineer Review: Low-Cost LLM-as-a-Judge & `image_number_start`/`stop` Boundary Design
4. Complete Manual Setup Steps (from `README.md` environment -> PostgreSQL + `pgvector` single-circular DB readiness)
5. Your Exact **Next 2–3 Steps** Before Scaling to 2025–2026 Circulars

---

## 1. Completeness Audit: Is Circular `13730` Extracted Completely?

| Source | What Was Checked | Observed Completeness & Gap |
| :--- | :--- | :--- |
| **Webpage HTML** (`circular_13730.html`) | `#doublescroll > table.td` (`356` `<p>` blocks, `14,549` words, `2` HTML tables, `38` `.jpg` images) | **100% Complete for Main Directions (`Paragraphs 1 to 21(2)`).** All `356/356` paragraphs, `44/44` cells of `Table 1`, `83/83` cells of `Table 2`, and `38/38` images are retained inside `outputs/full_circular_13730_hybrid_recommended.md`. |
| **83-Page Official PDF** (`circular_13730.pdf`) | Pages `1–83` via `PyMuPDF` + `pdfplumber` | **Contains Extra Annexes NOT Inline in HTML:**<br>• **Pages `1–58`:** Same main body (`Paras 1–21(2)`), **but** Word-to-PDF math fonts doubled italic variables (`𝐴𝐴𝐴𝐴𝐴𝐴𝐴𝐴𝐴𝐴`, `𝛿𝛿𝑖𝑖`), `Page 1` bordered paragraphs were misread as `cols=1` tables, `Page 34` split 3-column tables into `7`/`9` phantom columns, and `Page 35` generated empty `3x9` grid artifacts.<br>• **Pages `59–76`:** **Annex II** (SA-CCR illustrative worked examples — only linked as an external `.pdf` URL in HTML).<br>• **Pages `77–83`:** **Annex III** (Pillar 3 Disclosure Templates `Table CCRA`, `CCR1`–`CCR5` — `pdfplumber` smeared `Template CCR1` on `Page 78` into `17x15` sparse `None`-padded columns). |

**Key Conclusion:** If you validate **HTML body rules (`Paras 1–21`)**, extraction is already `100%` complete. If you also need **Annex II & Annex III** for `13730` (and for PDF-only circulars without HTML), you must include our **PDF Complex-Page Fallback** below.

---

## 2. Production Decision-Making Strategy (Cheap -> Expensive)

**Core Rule:** HTML is always **Priority 1**. PDF is used **only when HTML body text is missing/empty OR for Annex PDFs missing inline from HTML**. Never pay an LLM token for plain HTML prose or clean unmerged tables.

```text
INPUT CIRCULAR (HTML + Attached PDF)
  │
  ├─► [BRANCH A: HTML CONTENT EXISTS (>= threshold words, not image-only shell)]
  │     │
  │     ├─► 1. Site Noise Filter ($0.00):
  │     │      Scope strictly inside `#doublescroll`. Drop `.gif`, `APDF_`, logo names, `<45x45px` icons.
  │     │
  │     ├─► 2. Prose Text ($0.00 — Manual/Deterministic):
  │     │      `Selectolax` (`LexborHTMLParser`) / `BS4` -> clean Markdown headings, links, sub/sup.
  │     │
  │     ├─► 3. HTML Tables (Deterministic Symmetry Check -> Route):
  │     │      • SIMPLE TABLE (no body `colspan > 1` mismatch, rectangular matrix, no math images inside):
  │     │          ──► Method 3: 2D Grid Unfolding ($0.00, <1ms)  [e.g., Table 1]
  │     │      • COMPLEX TABLE (uneven `colspan`, multi-level nested headers, footnotes/formulas):
  │     │          ──► Method 4: Cloud VLM Table Agent (~$0.001–$0.002) [e.g., Table 2]
  │     │
  │     └─► 4. Embedded Content Images (Cheap -> Expensive):
  │            • Compact single-line formula (`width <= 672` & `height <= 192`, non-table context):
  │                ──► Try Method 2 (`RapidLaTeXOCR`, $0.00) -> validate balanced `{}` & non-empty
  │                    └─ Fails brace/length check? Escalate to Cloud VLM.
  │            • Mixed text+math, tall formula blocks, tables-with-formulas:
  │                ──► Method 4: Cloud VLM (`gemini-2.5-flash` + Key Rotation + SHA-256 Cache)
  │
  └─► [BRANCH B: PDF FALLBACK (HTML missing, OR Annexes like PDF Pages 59–83)]
        │
        └─► Inspect each PDF page deterministically ($0.00 via PyMuPDF + pdfplumber):
              1. Drop boilerplate headers/footers & rotated `"Withdrawn"` watermarks.
              2. Clean text-only page (`chars > 200`, `0` multi-col tables, `0` embedded images, `0` doubled-italic glyphs):
                   ──► Deterministic PyMuPDF text ($0.00).
              3. Simple bordered table (`cols >= 2`, `<25%` blank/None cells, no doubled math):
                   ──► Deterministic `pdfplumber` ($0.00) [e.g., Page 19 `Table 1`]; ignore `cols == 1` text frames.
              4. Complex PDF page (scanned `chars < 50`, sparse/broken `pdfplumber` grid like `Page 34`/`Page 78`,
                 doubled math `𝐴𝐴`/`𝛿𝛿` glyphs, or embedded diagrams):
                   ──► Render ONLY that page as PNG (150–200 DPI) -> Method 4 Cloud VLM (~$0.001/page).
```

### Why `Method 1` (`RapidOCR`) and `Method 5` (`qwen2.5vl:3b`) Are Excluded From Critical Math/Table Routing
- `RapidOCR` turned `\delta_i` into `8,`, misread clause numbers (`(iii)` -> `川i`), dropped spaces, and flattened tables.
- Local `qwen2.5vl:3b` omitted definitions `(i)–(iii)` on `12/38` images, **dropped `\sqrt` on `13730_img_27`** (silently altering the formula), looped on `img_24`/`img_26`, and hit `HTTP 500` on `img_36`.

---

## 3. Honest AI-Engineer Review of Your Two Design Ideas

### Idea A: "Can I add an agent or LLM-as-a-Judge to verify outputs at minimum cost?"
**Verdict: YES — build a 2-Layer Judge (95% Deterministic Python Rules + 5% Spot-Check LLM), NOT a full-document LLM Judge.**

1. **Layer 1 — Zero-Cost Deterministic Gate (`$0.00`, runs on 100% of circulars & assets):**
   Catches almost every failure automatically before spending a single API token:
   - **Prose Retention:** Verify deterministic HTML `<p>` word count matches output Markdown (`>=98%`).
   - **LaTeX Syntax Integrity:** Check balanced `$` parity and `{ == }` braces (this `$0.00` rule alone caught `13730_img_26`'s missing `}`!).
   - **Table Health:** Reject tables with duplicate header names (`len(headers) != len(set(headers))` — catches `Table 2` `Asset Class | Asset Class`), inconsistent column counts per row, or `>30%` `None`/empty cell bloat (catches `Page 34`/`78` `pdfplumber` grids).
   - **PDF Corruption Detector:** Regex for doubled-italic math (`[𝐴-𝑧]{2,}`) or repetition loops (`\n{4,}` / `!{4,}`).
   - **Image Omission Heuristic:** Flag suspiciously short VLM output relative to image pixel area (`len(text) / (w*h)`).
2. **Layer 2 — Targeted LLM Judge (`~$0.001–$0.002`, triggered ONLY on Layer-1 flags + ~5% random QA sample):**
   - Sends **only** the flagged asset image (or 1 rendered PDF page PNG) + the extracted Markdown snippet to `gemini-2.5-flash` asking for a tiny JSON verdict (`{"pass": bool, "error_type": str, "fixed_markdown": str}`).
   - Never pass the whole 15,000-word circular through a Judge LLM.

### Idea B: "Add `image_number_start` and `image_number_stop` to differentiate where the next image, text, or table starts (and help chunking)?"
**Verdict: Your goal is 100% right, but refine the boundary format before implementing.**

- **Why your intuition is right:** Without explicit start/stop boundaries in the assembled document, neither your validator nor your future chunker can tell where normal prose ends and an extracted image formula or complex table begins/ends (causing split tables or broken equations during chunking).
- **Why raw `image_number_start` / `image_number_stop` alone is awkward:**
  1. One image block (`13730_img_05`) is a single item, not a range of image numbers — unless paired across *every* asset type (**tables** and **PDF pages** also need clear start/stop boundaries!).
  2. If a chunk spans text + `img_05` + `img_06`, tracking chunk-level `image_ids: [...]` / `table_ids: [...]` (or `block_seq_start` / `block_seq_end`) is much cleaner than overloading `image_number_start`/`stop` for both document boundaries and chunk metadata.
- **Recommended Industry Pattern — Typed Paired Boundary Markers (Zero Visual Clutter):**
  Wrap every extracted non-prose block in standardized HTML comments (invisible in Markdown preview, 100% parseable by regex & chunkers):
  ```markdown
  <!-- ASSET_START type="image" id="13730_img_05" seq="5" method="vlm_api" -->
  $$ AddOn^{aggregate} = \sum_{asset class} AddOn^{asset class} $$
  <!-- ASSET_END type="image" id="13730_img_05" -->

  <!-- ASSET_START type="table" id="13730_tbl_02" seq="2" method="vlm_table_agent" -->
  | Asset Class | Sub-Class | Supervisory Factor | ... |
  ...
  <!-- ASSET_END type="table" id="13730_tbl_02" -->
  ```
  - Every `ASSET_START` / `ASSET_END` block gives you unambiguous **block boundaries** for your Validator/Judge AND atomic **keep-together boundaries** for future chunking, where each chunk later stores `asset_ids_included`, `block_seq_start`, `block_seq_end`, and `section_heading`.

---

## 4. Complete Manual Setup Runbook (Reading From `README.md` -> Single-Circular DB Ready)

Follow these exact steps manually from `D:\rbi-circulars-chatbot` to prepare everything for Circular `13730` before scaling to 2025–2026 circulars (do **not** implement chunking yet).

### Phase A — Verify Experiment Python Environment & Keys (From `README.md`)
```powershell
cd D:\rbi-circulars-chatbot

# 1. Verify isolated venv & packages (zero broken deps)
.\experiments\circular_13730\.venv\Scripts\python.exe -m pip check

# 2. Verify root .env has keys loaded (never print raw values)
.\experiments\circular_13730\.venv\Scripts\python.exe -c "import sys; sys.path.insert(0, 'experiments/circular_13730'); from config import get_gemini_keys, get_openrouter_keys; print('Gemini keys:', len(get_gemini_keys()), 'OpenRouter keys:', len(get_openrouter_keys()))"
```

### Phase B — Set Up PostgreSQL + `pgvector` Manually (First-Time Setup)
On this Windows machine, `postgresql-x64-18` is installed on port `5432` **without** `pgvector` DLLs yet, and `docker.exe` is installed. Using Docker on port `5433` gives an isolated PostgreSQL 18 + `pgvector` instance with zero conflict:

```powershell
# 1. Start PostgreSQL 18 + pgvector container (choose your own password)
docker run -d `
  --name rbi-pgvector `
  -e POSTGRES_USER=postgres `
  -e POSTGRES_PASSWORD=rbi_local_pass `
  -e POSTGRES_DB=rbi_circulars `
  -p 5433:5432 `
  -v rbi_pgdata:/var/lib/postgresql/data `
  pgvector/pgvector:pg18

# 2. Verify container is running and enable pgvector extension
docker ps
docker exec -it rbi-pgvector psql -U postgres -d rbi_circulars -c "CREATE EXTENSION IF NOT EXISTS vector; \dx"
```

*(Note: If Docker Desktop isn't started yet, start Docker Desktop first, wait until tray icon is green, then run the commands above. Check `psycopg2-binary` inside `.venv` before running a DB script later: `.\experiments\circular_13730\.venv\Scripts\python.exe -m pip install psycopg2-binary`.)*

### Phase C — Understand & Create the Relational Tables for Circular `13730`
Apply [src/preprocessing/schema.sql](../../src/preprocessing/schema.sql) manually (read-only execution against the DB, without altering `src/preprocessing/schema.sql`):

```powershell
Get-Content D:\rbi-circulars-chatbot\src\preprocessing\schema.sql -Raw | docker exec -i rbi-pgvector psql -U postgres -d rbi_circulars
docker exec -it rbi-pgvector psql -U postgres -d rbi_circulars -c "\dt"
```

**What those 4 tables hold for Circular `13730`:**
1. **`circulars`** (`doc_uid` PK): `1` row holding Circular `13730` metadata (`ACTIVE`, `2026`, `RBI/2026-27/284`, `source_strategy`, `image_count=38`, `table_count=2`, `clean_markdown`, `content_sha256`).
2. **`circular_images`** (`image_id` PK -> `doc_uid` FK): `38` rows holding each image's local path, dimensions, `preceding_context`, `following_context`, `anchor_marker`, and extracted `agent_description`.
3. **`circular_tables`** (`table_id` PK -> `doc_uid` FK): `2` HTML rows (`13730_tbl_01` simple `is_complex_merged=FALSE`, `13730_tbl_02` complex `is_complex_merged=TRUE`), storing `table_markdown`, `table_html`, `table_json` (`JSONB`), and `agent_summary` (+ Annex II/III PDF tables if included).
4. **`preprocessing_checkpoints`** (`doc_uid` PK -> `doc_uid` FK): Tracks `status`, duration, hash, and errors so re-runs skip already-completed circulars.

*(And later, only when you move to chunking, you will add the 5th table `circular_chunks` with `embedding vector(...)` + `HNSW` + `GIN` indexes.)*

### Phase D — Verify Data Inside PostgreSQL Manually (After Loading Circular `13730`)
```powershell
docker exec -it rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT doc_uid, circular_id, image_count, table_count, LENGTH(clean_markdown) AS md_chars FROM circulars;"
docker exec -it rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT table_id, row_count, col_count, is_complex_merged, extraction_method FROM circular_tables;"
docker exec -it rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT COUNT(*) AS images_loaded FROM circular_images WHERE doc_uid LIKE '%13730%';"
```

---

## 5. Your Next 2–3 Concrete Steps (In Small Increments)

Do **not** touch chunking or 2025/2026 batch ingestion yet. Take these **3 small validated steps** next inside `experiments/circular_13730/`:

1. **Step 1 — Validate PDF Annex Strategy on `13730` (`pages 59–83`):**
   Before writing the DB loader, decide whether Circular `13730`'s stored `clean_markdown` should include **HTML only (`Paras 1–21(2)`)** or **HTML + PDF-only Annex II & III (`pages 59–83` routed through the Branch B page-PNG VLM fallback)**, and test that PDF page-image table extraction on `Page 34` and `Page 78` (`Template CCR1`) so PDF tables are verified just like HTML.
2. **Step 2 — Finalize Best-Approach Production Extractor Inside `experiments/circular_13730/` (With `ASSET_START/END` Markers + Layer-1 Judge):**
   Create one clean script in `experiments/circular_13730/` implementing the winning Hybrid Router (`Selectolax` prose + `Method 3` simple tables + `Method 2` small formulas + `Method 4` complex tables/images + optional PDF Annex fallback), emitting `<!-- ASSET_START ... -->` / `<!-- ASSET_END ... -->` boundaries and running the `$0.00` Layer-1 deterministic quality gate (fixing `13730_img_26` missing `}`).
3. **Step 3 — Stand Up PostgreSQL + `pgvector` Container & Load Circular `13730` Only:**
   Start the `rbi-pgvector` PostgreSQL 18 container, apply `schema.sql`, install `psycopg2-binary` in `experiments/circular_13730/.venv`, load Circular `13730`'s clean package into `circulars`, `circular_images`, `circular_tables`, and `preprocessing_checkpoints`, and manually inspect all rows in `psql` before moving to chunking or 2025–2026 batching.
