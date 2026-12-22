# RBI Circulars Chatbot — Implemented Pipeline (Ingestion → Verified Storage)

**Document date:** 18 December 2026  
**File:** `ingestion-18.md`  
**Scope:** only features implemented in this repository today, in actual execution order.  
**Boundary:** the implemented pipeline stops after **preprocessed text + chunks + embeddings stored in PostgreSQL/pgvector + automated verification**. Retrieval, reranking, answer generation and chat UI are **not implemented** and are listed only in the “Implemented vs not implemented” section.

---

## 1. Project in simple words

- RBI publishes circulars as messy HTML pages and PDF files.
- This project downloads them, cleans them into Markdown and structured JSON, cuts the text into small “chunks”, converts each chunk into a numeric “meaning fingerprint” (embedding), and stores everything in PostgreSQL with the `pgvector` extension.
- Later, a chatbot can use these fingerprints to find relevant passages by meaning. That chatbot part is not built yet.

### 1.1 Implemented pipeline at a glance

| Stage | Runs | Main scripts / modules | Main result |
| :--- | :--- | :--- | :--- |
| **1. Raw ingestion** | 4 steps | `ingest_notifications.py`, `extract_withdrawn_circulars.py`, `scrape_circular_details.py`, `download_all_contents.py` | Raw HTML, PDFs, catalogues in SQLite/CSV/JSON |
| **2. Preprocessing** | 7 sub-steps | `run_preprocessing.py` + `src/preprocessing/` | Clean Markdown + JSON packets + images + pre-vector PostgreSQL rows |
| **3. Storage pipeline** | 6 stages | `run_pipeline.py` + `src/pipeline/` | Token chunks, local BGE-M3 embeddings, pgvector storage, verification report |

### 1.2 Current data snapshot (measured 18 Dec 2026)

| Item | Value |
| :--- | :--- |
| Active notifications in catalogue | **605** (2025: 202, 2026: 403) — all with HTML + PDF |
| Withdrawn catalogue rows | **10,800** (RRA 2.0: 714, Regulation: 9,458, Supervision: 628) |
| Withdrawn unique links scraped in detail | **3,430** |
| Active raw files | 605 HTML (6.20 MB) + 605 PDF (248.99 MB) |
| Withdrawn raw files | 3,231 HTML (76.67 MB) + 17 sample PDFs (11.14 MB) |
| SQLite catalogue DB | `data/rbi_withdrawn_circulars.db` (~201 MB) |
| Preprocessed packet files | **694** (605 active + 89 withdrawn) — Markdown 9.41 MB, JSON 21.88 MB |
| Images extracted (preprocessing) | **43** across 6 documents (38 in `active_13730`) |
| Tables extracted | **463** at preprocessing checkpoint; **453** currently loaded in PostgreSQL |
| Merger-complex documents | **92** loaded documents have ≥1 merged table (155 merged tables) |
| CSS watermark detected | **148** loaded documents |
| Documents in PostgreSQL | **689** (605 ACTIVE, 84 WITHDRAWN) |
| Source strategies in PostgreSQL | `HTML_PRIMARY` 664, `HTML_COVER_PLUS_PDF` 24, `METADATA_CARD` 1 |
| Chunks stored | **3,510** (all embedded) |
| Chunk types | prose 2,802; mixed 430; table 278; formula 0 |
| Chunk token sizes | min 109; average 778; max 987; 3,139 in 512–1,024 band; 0 over 1,024 |
| Embedding model | `BAAI/bge-m3`, revision `5617a9f61b028005a4858fdac845db406aefb181`, 1024-d, local CPU |
| Vector cache | 3,283 rows in `embedding_cache.sqlite` |
| Image processing (Stage 3) | 43 rows: 17 `OK` via `vlm_gemini`, 26 `OFFLINE_ONLY` via `context_only`, 0 `FAILED` |
| Stage-run ledger | 6,942 rows: 4,844 `SUCCESS`, 2,090 `SKIPPED`, 8 `ABANDONED`, 0 `FAILED` |
| Document stage status | all 689 documents at `VERIFIED` |
| Latest full verification report | 17 Dec 2026 08:22 — 688 docs, 3,509 chunks, 15/15 PASS (`storage_verification_20261217_082237.md`) |
| Latest targeted verification report | 17 Dec 2026 18:08 — 6 docs, 105 chunks, 15/15 PASS (`storage_verification_20261217_180851.md`) |

> Note: 694 preprocessing packets exist on disk, while PostgreSQL currently has 689 documents. Five withdrawn packet files are not in the DB after a dedupe cleanup (backups `backup_before_dedupe.sql` and `backup_rbi_circulars_20261217.dump` exist in the project root). All 689 DB documents have chunks, embeddings and `VERIFIED` status.

---

## 2. Short glossary

| Term | Simple meaning |
| :--- | :--- |
| **HTML / DOM** | Web page format / its tree-like structure that code walks to read headings, paragraphs, tables and images. |
| **PDF** | Fixed-layout document format. |
| **Boilerplate** | Website menus, forms, scripts and headers that are not part of the circular. |
| **WAF / anti-bot** | RBI's firewall that can block automated downloads. |
| **Markdown** | Simple readable text format using `#` headings, `**bold**`, `|` tables. |
| **YAML frontmatter** | Metadata block at the top of a Markdown file between `---` lines. |
| **Anchor token** | Temporary placeholder such as `[[IMAGE_REF: ...]]` or `[[TABLE_REF: ...]]` marking where an image/table belongs. |
| **Metadata card** | A short factual text generated when no HTML/PDF content exists for a record. |
| **JSON / JSONL** | Structured data file / one JSON object per line. |
| **SHA-256 hash** | A unique fingerprint of content; changes when content changes. |
| **Idempotent** | Re-running gives the same result and does not duplicate rows. |
| **Checkpoint** | Saved progress state that allows resuming after interruption. |
| **SQLite** | Lightweight file-based database used for raw catalogues. |
| **PostgreSQL** | Main relational database server used for documents, chunks and vectors. |
| **pgvector** | PostgreSQL add-on that stores vectors and searches them by similarity. |
| **HNSW index** | Fast approximate nearest-neighbour index used by pgvector. |
| **Embedding / vector** | A list of numbers representing the meaning of text; similar texts have similar vectors. |
| **Dimension** | Number of values in a vector (here 1,024). |
| **Normalisation** | Scaling a vector to length 1. |
| **Cosine distance** | Measure of directional difference between vectors (used by the HNSW index). |
| **Token / tokenizer** | Model's text piece / tool that splits text into tokens and counts them exactly. |
| **Chunk / overlap** | Stored piece of document text (max 800 tokens target) / repeated tail text (140 tokens) at the start of the next chunk. |
| **Cache / provenance** | Local store of computed vectors / record of which model, revision, dimension and time produced each vector. |
| **Stage ledger** | Table recording every attempt of every pipeline stage with status, timing and counts. |
| **LLM / VLM / OCR** | Large language model / vision-language model / optical character recognition (image → text). |
| **LaTeX** | Text notation for mathematical formulas. |
| **Metadata** | Descriptive fields such as title, date, department, circular number, year, status. |

---

## 3. End-to-end flow and module connections

```
RBI website
   |
   +-- Active notifications -------------------------+
   |     ingest_notifications.py                    |
   |     -> data/notifications/html + pdfs          |
   |     -> data/active_notifications.json/.csv     |
   |     -> SQLite active_notifications             |
   |                                                |
   +-- Withdrawn circulars -------------------------+
         extract_withdrawn_circulars.py             |
         scrape_circular_details.py                 |
         download_all_contents.py                   |
         -> data/html + data/pdfs                   |
         -> data/all_withdrawn_circulars.json/.csv  |
         -> SQLite withdrawn_circulars +            |
            circular_link_details                   |
                                                    v
                  Stage 2: run_preprocessing.py + src/preprocessing/
                  source_router -> image_extractor -> table_extractor
                  -> agent_router -> text_cleaner -> markdown_assembler
                  -> checkpoint -> pg_loader
                  -> data/processed/{markdown,json,images} + PG pre-vector tables
                                                    |
                                                    v
                  Stage 3: run_pipeline.py + src/pipeline/
                  LOADED -> PREPROCESSED -> CHUNKED -> EMBEDDED -> STORED -> VERIFIED
                  -> data/processed/{markdown_enhanced,chunks}
                  -> PostgreSQL circular_chunks (vector 1024 + HNSW + tsvector)
                  -> verification report
```

### 3.1 Handoff contracts between modules

| Handoff | Data passed | Where it lives |
| :--- | :--- | :--- |
| Raw ingestion → preprocessing | Catalog JSONs + local HTML/PDF paths + text character counts | `data/active_notifications.json`, `data/all_withdrawn_circulars.json`, raw files |
| Preprocessing modules | `CircularTask` → `ExtractedImage` / `ExtractedTable` → `PreprocessedDocument` | In-memory Python dataclasses |
| Preprocessing → Stage 3 | Markdown file + JSON packet (metadata, text, image list, table list) | `data/processed/markdown/`, `data/processed/json/` |
| Stage 3 internal | `DocumentRecord` → enhanced Markdown → chunk rows → vector map | In memory + `data/processed/` + PostgreSQL |
| Stage 3 → verification | Database rows only | `circular_chunks`, `circulars`, `image_extractions`, `pipeline_stages` |

### 3.2 Stable identifiers

| Identifier | Format | Used by |
| :--- | :--- | :--- |
| `doc_uid` | `active_<circular_id>` / `withdrawn_<circular_id>` (or `withdrawn_<section_key>_<sr_no>`) | Every file name, JSON packet and DB table |
| `image_id` | `<doc_uid>_img_<NN>` | Image anchor, `circular_images`, `image_extractions` |
| `table_id` | `<doc_uid>_tbl_<NN>` | Table anchor, `circular_tables` |
| `chunk_id` | `<doc_uid>_chunk_<NNNN>` | Primary key of `circular_chunks` |
| `extraction_id` | `<doc_uid>_imgext_<NN>` | Primary key of `image_extractions` |
| `content_sha256` | SHA-256 of Markdown or chunk text | Deduplication and embedding cache key |

---

## 4. Execution sequence overview

| # | Step | Script / module | Output location |
| :---: | :--- | :--- | :--- |
| 1 | Active notification ingestion | `ingest_notifications.py` | `data/notifications/`, `data/active_notifications.*`, SQLite |
| 2 | Withdrawn catalogue extraction | `extract_withdrawn_circulars.py` | `data/all_withdrawn_circulars.*`, section CSVs, SQLite |
| 3 | Withdrawn link detail scraping | `scrape_circular_details.py` | `data/circular_link_details.*`, SQLite |
| 4 | Withdrawn raw content archiving | `download_all_contents.py` | `data/html/`, `data/pdfs/`, updated catalogues |
| 5 | Preprocessing: selection & source routing | `source_router.py` | `CircularTask` list |
| 6 | Preprocessing: image extraction & watermark detection | `image_extractor.py` | `data/processed/images/`, image records |
| 7 | Preprocessing: table extraction & unfolding | `table_extractor.py` | table records (Markdown/HTML/JSON) |
| 8 | Preprocessing: optional agent enrichment | `agent_router.py` | agent status/description/summary |
| 9 | Preprocessing: text extraction & cleaning | `text_cleaner.py` | DOM→Markdown text, PDF text, metadata cards |
| 10 | Preprocessing: Markdown/JSON assembly | `markdown_assembler.py` | `data/processed/markdown/`, `data/processed/json/` |
| 11 | Preprocessing: checkpointing & PostgreSQL load | `checkpoint.py`, `pg_loader.py` | checkpoint JSON, PG pre-vector tables |
| 12 | Stage 3: selection, metadata validation, LOADED | `document_loader.py`, `metadata.py`, `orchestrator.py` | `circulars`, stage ledger |
| 13 | Stage 3: image tracking, cleaning, PREPROCESSED | `image_tracking.py`, `cleaning.py`, `llm_client.py` | `markdown_enhanced/`, `image_extractions` |
| 14 | Stage 3: chunking (CHUNKED) | `chunking.py` | `data/processed/chunks/`, `circular_chunks` |
| 15 | Stage 3: embedding (EMBEDDED) | `embeddings.py` | vectors in `circular_chunks`, SQLite cache |
| 16 | Stage 3: storage, schema, migrations (STORED) | `repository.py`, `db.py`, `schema.sql` | PostgreSQL tables/indexes |
| 17 | Stage 3: verification (VERIFIED) | `verification.py`, `run_pipeline.py` | verification report, stage state |
| 18 | Cross-cutting orchestration, parallelism, reliability | `orchestrator.py`, `checkpoint.py`, logging modules | logs, ledger, checkpoints |

---

## 5. Step-by-step documentation

### Step 1 — Active notification ingestion (`ingest_notifications.py`)

| Topic | Explanation |
| :--- | :--- |
| **Step** | Discovers active notifications, downloads pure HTML + official PDF, extracts text, stores metadata and files. |
| **Purpose** | Keep an untouched, offline, resumable copy of live RBI circulars in both formats. Avoids re-scraping when preprocessing changes. |
| **Logic** | Discover latest and yearly archive lists (ASP.NET POST with hidden form fields) → for each circular: visit page with browser-like session → strip to circular container (`#doublescroll` / `#NotificationUser`) → save HTML → request PDF with the same session, `Referer` and `Accept: application/pdf` → verify `%PDF` → extract PDF text with PyMuPDF → parse reference links → write SQLite row + report → export CSV/JSON. |
| **Libraries** | `requests` (HTTP + session cookies), `BeautifulSoup` (HTML parse), `pymupdf` (PDF validation/text), `sqlite3`, `ThreadPoolExecutor`, `python-dotenv` (env). |
| **Selection** | `requests.Session` chosen because RBI's WAF requires cookies from the page visit before PDF download; PyMuPDF is fast and single-library for both validation and text; SQLite keeps this stage independent from PostgreSQL. |
| **Alternatives** | Selenium/Playwright (real browser) — heavier and unnecessary for cookie-based access; `pdfminer`/`pdfplumber` — slower and not needed for raw text; storing only JSON/CSV — loses queryable index and idempotent upsert. |
| **Implementation** | Thread pool (`--workers`, default 2) with polite `--delay` (default 0.4 s). `INSERT OR REPLACE` into `active_notifications` keyed by circular id; existing `RAW_STORED` records with local PDF are skipped on rerun. Exports refreshed at end (`save_manifest_and_exports`). Per-circular reports in `data/checkpoints/reports/`. |
| **Data** | **605** active notifications discovered (2025: 202; 2026: 403). Produced **605 HTML (6.20 MB)**, **605 PDF (248.99 MB, avg ~402 KB)**, HTML text **4.33 M chars**, PDF text **6.14 M chars**, **3,109** sub-links. All 605 rows `RAW_STORED`. |
| **Output** | `data/notifications/html/notification_<id>.html`, `data/notifications/pdfs/notification_<id>.pdf`, `data/active_notifications.json/.csv`, table `active_notifications` in `data/rbi_withdrawn_circulars.db`, reports under `data/checkpoints/reports/`. |
| **Verification** | HTML/PDF file counts match catalogue (605/605); every PDF begins with `%PDF`; SQLite count = 605; `url` and `pdf_url` are separate; reports exist for each document. |

### Step 2 — Withdrawn circulars list extraction (`extract_withdrawn_circulars.py`)

| Topic | Explanation |
| :--- | :--- |
| **Step** | Scrapes the three withdrawn-circular tables from RBI's portal and saves the base list. |
| **Purpose** | Builds the master index of withdrawn circulars with separated webpage and PDF links. |
| **Logic** | Download portal HTML → locate `div#1` (RRA 2.0), `div#2` (Regulation), `div#3` (Supervision) → parse each row (`sr_no`, date, subject, department, circular number, URLs) → classify each link as web page or PDF strictly → save section CSVs, combined CSV/JSON and SQLite. |
| **Libraries** | `requests`, `BeautifulSoup`, `json`, `csv`, `sqlite3`. |
| **Selection** | Pure HTML parsing is sufficient because the portal tables are server-rendered; direct SQLite + CSV gives both queryable index and human-readable export. |
| **Alternatives** | Headless browser automation — not needed for static HTML; API access — RBI provides none; storing only links without metadata — prevents later filtering and auditing. |
| **Implementation** | `extract_section_1/2/3` handle different link placements in each table; URL fields are strictly separated (`url` only HTML pages, `pdf_url` only PDFs, plus `subject_url`, `circular_number_url`). |
| **Data** | **10,800** rows total: RRA 2.0 **714**, Regulation **9,458**, Supervision **628**. **3,520** rows hyperlinked, **7,280** unlinked; unique links **3,430** (3,422 both web+PDF, 6 PDF-only, 2 web-only). |
| **Output** | `data/all_withdrawn_circulars.csv/.json`, `data/rra_2_0_withdrawn_circulars.csv`, `data/regulation_withdrawn_circulars.csv`, `data/supervision_withdrawn_circulars.csv`, SQLite table `withdrawn_circulars`. |
| **Verification** | Row counts equal the three portal tables (714 + 9,458 + 628 = 10,800); section CSVs and SQLite counts match; every `.pdf` link is only in `pdf_url`, never in `url`. |

### Step 3 — Withdrawn link detail scraping (`scrape_circular_details.py`)

| Topic | Explanation |
| :--- | :--- |
| **Step** | Visits each unique linked withdrawn circular page and extracts deep metadata and body text. |
| **Purpose** | Adds PDF link, master circular number, title, date, addressed-to, withdrawal note and plain text needed for preprocessing. |
| **Logic** | Read unique URLs from SQLite → polite threaded fetch → parse DOM → extract metadata and text (or direct PDF link when the URL itself is a PDF) → pause on HTTP 418/429 WAF responses → batch-insert into SQLite (every 20 rows) → refresh CSV/JSONL exports. |
| **Libraries** | `requests`, `BeautifulSoup`, `ThreadPoolExecutor`, `sqlite3`, `json`, `csv`. |
| **Selection** | Thread pool with delay (default 4 workers, 0.3 s) balances speed and WAF safety; SQLite `INSERT OR REPLACE` gives idempotent reruns. |
| **Alternatives** | Synchronous fetching — too slow for 3,430 pages; high concurrency — risks WAF blocks; storing only raw HTML — would skip structured metadata. |
| **Implementation** | `fetch_single` / `parse_circular_html`; PDF URLs handled without HTML parse; results stored in `circular_link_details` with index on `pdf_url`; optional positional `limit` and `section` filters. |
| **Data** | **3,430** unique links processed; **3,428** rows with PDF URL; **3,424** rows with non-empty body text. Files: CSV ~1.1 MB, JSONL ~25.4 MB. |
| **Output** | `data/circular_link_details.csv`, `data/circular_link_details.jsonl`, SQLite table `circular_link_details`. |
| **Verification** | SQLite row count = 3,430; PDF links separate from webpage URLs; content text present for the large majority; rerun skips/upserts existing rows cleanly. |

### Step 4 — Withdrawn raw content archiving (`download_all_contents.py`)

| Topic | Explanation |
| :--- | :--- |
| **Step** | Downloads pure inner HTML for withdrawn circulars, extracts HTML text and optionally saves official PDFs. |
| **Purpose** | Provides clean raw HTML and PDF copies plus local paths and text character counts for preprocessing and source routing. |
| **Logic** | Select rows from `circular_link_details` with status 200 → fetch webpage (and PDF when `--save-pdf`) → strip site boilerplate to pure circular container → save `data/html/circular_<id>.html` (and `data/pdfs/`) → extract text with PyMuPDF → store in SQLite → update `all_withdrawn_circulars` with paths, `has_html`, byte sizes and text character counts → export CSVs/JSON. |
| **Libraries** | `requests`, `BeautifulSoup`, `pymupdf`, `ThreadPoolExecutor`, `sqlite3`, `json`, `csv`. |
| **Selection** | Reuses the already-parsed `circular_link_details` URLs to avoid repeat discovery; writes both HTML text and PDF text so preprocessing can compare sizes. |
| **Alternatives** | Download only PDFs — would lose HTML structure for table/image extraction; download only HTML — misses PDF enclosures; keeping full webpage HTML — includes heavy boilerplate. |
| **Implementation** | Rows already marked 200 with `raw_html` are skipped; atomic-ish file writes; `sync_final_exports()` updates `circular_link_details.csv` and master withdrawn JSON/CSV. |
| **Data** | **3,231** withdrawn HTML files (**76.67 MB**) and **17** withdrawn PDF files (**11.14 MB**, sample). Catalogue marks **3,512** withdrawn records as having HTML, including shared/duplicate links. |
| **Output** | `data/html/circular_<id>.html`, `data/pdfs/*.pdf` (when requested), updates to `data/all_withdrawn_circulars.json/.csv` and SQLite. |
| **Verification** | File counts match rows with local HTML paths; HTML files are non-empty; catalogue fields `has_html`, `html_local_path`, `html_text_chars`, `html_bytes` populated; PDF count matches `--save-pdf` scope. |

### Step 5 — Preprocessing: task selection and source routing (`run_preprocessing.py`, `source_router.py`)

| Topic | Explanation |
| :--- | :--- |
| **Step** | Selects documents for 2025–2026 and chooses how each should be processed. |
| **Purpose** | Ensure correct handling of different RBI storage patterns (HTML only, HTML cover + PDF annex, or metadata only). |
| **Logic** | Load active and withdrawn catalogues → filter by year and scope → build `CircularTask` objects → choose strategy: `METADATA_CARD` if no local HTML; `HTML_COVER_PLUS_PDF` if `pdf_chars > max(html_chars × 1.3, html_chars + 1500)`; otherwise `HTML_PRIMARY`. Supports scope, years, limit, explicit UIDs and a curated 5-document sample suite. |
| **Libraries** | Standard `json`, `re`, `pathlib`, `dataclasses`. |
| **Selection** | Deterministic character-count rule is simple, explainable and fast; no AI needed. |
| **Alternatives** | Always append PDF text — duplicates full HTML circulars (observed issue); manual spreadsheet — not repeatable; LLM-based routing — slower/costly and unnecessary. |
| **Implementation** | `load_active_tasks`, `load_withdrawn_tasks`, `_decide_strategy`, `select_tasks`; withdrawn UID suffix `_2` added only on duplicate `doc_uid` within the withdrawn list. |
| **Data** | **694** tasks processed at preprocessing: strategies `HTML_PRIMARY` **669**, `HTML_COVER_PLUS_PDF` **24**, `METADATA_CARD` **1**. In current PostgreSQL (689 docs): `HTML_PRIMARY` 664, `HTML_COVER_PLUS_PDF` 24, `METADATA_CARD` 1. |
| **Output** | Ordered list of `CircularTask` objects feeding the per-document preprocessing steps. |
| **Verification** | Task count matches scope/filters; `source_strategy` values recorded in JSON packets and `circulars`; sample suite covers flat tables, images, PDF-heavy circular and withdrawn edge cases. |

### Step 6 — Preprocessing: image extraction and watermark detection (`image_extractor.py`)

| Topic | Explanation |
| :--- | :--- |
| **Step** | Finds genuine images in HTML, saves them in circular-specific folders, records context, replaces `<img>` with an anchor. |
| **Purpose** | Preserve regulatory diagrams/formulas outside the text flow while keeping exact position and surrounding context. |
| **Logic** | Scan `<img>` tags → drop UI noise (`pdf.gif`, `APDF_` icons, spacer/print/accessibility icons) → resolve URL → download (or reuse existing local file) → validate with Pillow → skip micro icons under 45×45 px → atomic save → capture nearest preceding/following text (≤280 chars) → optional agent description → replace tag with `[[IMAGE_REF: <image_id>]]`. Separately, detect CSS background watermark URL via regex on inline styles. |
| **Libraries** | `BeautifulSoup`, `requests`, `Pillow (PIL)`, `re`, `urllib.parse`, `AgentRouter`. |
| **Selection** | Pillow validates real images cheaply; storing each image separately enables audit and manual review; size threshold removes decorative bullets. |
| **Alternatives** | Base64-embedding images in Markdown — bloats text and breaks storage; skipping images — loses diagrams/formulas; computer vision deduplication — unnecessary for 43 images. |
| **Implementation** | `extract_images_from_html` mutates the DOM in place; writes to `data/processed/images/<active|withdrawn>/<circular_id>/<doc_uid>_img_<seq>.<ext>`; fills `ExtractedImage` records. `detect_css_watermark` returns URL but does not remove styling. |
| **Data** | **43** images extracted from **6** documents: `active_13730` 38, `withdrawn_12816` 1, `active_12816` 1, `withdrawn_12800` 1, `active_13743` 1, `active_13744` 1. CSS watermark detected on **153** checkpoint documents / **148** loaded DB documents. |
| **Output** | Image files under `data/processed/images/`; image records inside JSON packets and later `circular_images`; anchor tokens in the DOM; `has_withdrawn_watermark` and URL fields. |
| **Verification** | 43 files on disk = 43 `circular_images` rows; dimensions recorded; no unresolved `[[IMAGE_REF]]` left in final Markdown; watermark flag matches detected URL. |

### Step 7 — Preprocessing: table extraction and merged-cell unfolding (`table_extractor.py`)

| Topic | Explanation |
| :--- | :--- |
| **Step** | Identifies real content tables, unfolds merged cells into a grid, converts to Markdown/HTML/JSON, replaces table with anchor. |
| **Purpose** | Turn human-formatted RBI tables into machine-readable structure without losing row/column meaning. |
| **Logic** | Skip nested/layout tables and PDF button rows (`_is_real_data_table`) → resolve `rowspan`/`colspan` into 2D matrix → format cells (preserve links, escape `|`) → lift repeated single-row captions above table → build GFM Markdown, cleaned semantic HTML, and JSON headers/rows → optional agent summary for merged tables → replace in DOM with `[[TABLE_REF: <table_id>]]`. |
| **Libraries** | `BeautifulSoup`, `re`, `urllib.parse`, dataclasses. |
| **Selection** | Deterministic grid unfolding is transparent, fast, offline and auditable; flattened text alone loses column relationships. |
| **Alternatives** | `pandas.read_html` — poor handling of RBI layout wrappers/merged cells; `pdfplumber` — only relevant to PDFs and unused in current HTML path; LLM table reasoning — optional hook, not relied on. |
| **Implementation** | `_unfold_html_table_to_grid`, `_matrix_to_markdown`, `_clean_semantic_table_html`, `extract_tables_from_html`. `is_complex_merged` set when any `rowspan>1` or `colspan>1`. Extraction method values: `DETERMINISTIC_FLAT`, `DETERMINISTIC_2D_UNFOLD` (and `AGENT_REASONED` only if agent returns enriched status). |
| **Data** | **463** tables extracted at checkpoint; **453** loaded rows in DB, across **207** documents. Methods: `DETERMINISTIC_FLAT` **298**, `DETERMINISTIC_2D_UNFOLD` **155**, `AGENT_REASONED` **0**. **92** loaded docs flagged `has_complex_tables`; **155** merged tables. |
| **Output** | Table records in JSON packets and `circular_tables` (Markdown, cleaned HTML, JSONB); inline Markdown tables in final `.md`. |
| **Verification** | Table count matches JSON/DB; every DB row has `table_json`; row/column counts recorded; no unresolved `[[TABLE_REF]]` remains; merged-cell tables present under deterministic method; HTML retains span attributes. |

### Step 8 — Preprocessing: optional agent enrichment (`agent_router.py`)

| Topic | Explanation |
| :--- | :--- |
| **Step** | Optional hook to send images or complex tables to an external LLM for description/summary. |
| **Purpose** | Enrich difficult images and merged tables when credentials are available, while keeping preprocessing fully functional offline. |
| **Logic** | If `LLM_PROVIDER` + `LLM_API_KEY` configured (provider `openai`), image path → base64 → OpenAI vision request returning JSON `{image_category, description}`; table → text summary prompt. On missing config/error, return deterministic offline fallback records. |
| **Libraries** | `requests` (HTTP to OpenAI API), `base64`, `json`. |
| **Selection** | Simple optional boundary keeps the core deterministic and cost-free; fallback prevents batch failure. |
| **Alternatives** | Built-in local VLM — heavier setup; forcing paid API — cost and availability risk; no image/table handling at all — loses context. |
| **Implementation** | `AgentRouter.describe_image`, `summarize_complex_table`; returns status `OFFLINE_CONTEXT_ONLY` / `OFFLINE_DETERMINISTIC_UNFOLD` when offline, `AGENT_ENRICHED` when successful. |
| **Data** | No Stage-2 agent enrichment executed in current corpus (`AGENT_REASONED` = 0); all 43 image records carry context descriptions; all 155 merged tables unfolded deterministically. |
| **Output** | `agent_status` and description/summary embedded in JSON records and DB rows. |
| **Verification** | `circular_images.agent_status` shows offline/context values; `circular_tables.extraction_method` confirms no agent dependency; pipeline never fails when keys are absent. |

### Step 9 — Preprocessing: text extraction and cleaning (`text_cleaner.py`)

| Topic | Explanation |
| :--- | :--- |
| **Step** | Converts cleaned HTML DOM into verbatim Markdown text; extracts PDF text when strategy is HTML+PDF; builds metadata cards when no content exists. |
| **Purpose** | Produce faithful, readable circular text with original wording, numbering, headings, lists and links. |
| **Logic** | HTML walk: remove scripts/styles/PDF icon row → use inner `table.td` wrapper as root if present → render headings, `<hr>`, lists (including roman numerals), paragraphs with Markdown links/bold, `<br>`, anchor-only paragraphs → normalize Unicode/spaces → join blocks. PDF path: PyMuPDF text blocks sorted top-to-bottom/left-to-right, page-number footers dropped, page markers added, appended as “Enclosed Regulatory Document”. Metadata card: factual short Markdown for records without content. |
| **Libraries** | `BeautifulSoup`, `pymupdf`, `unicodedata`, `re`. |
| **Selection** | Rule-based DOM walk preserves legal text exactly; avoids hallucination from AI rewriting. PyMuPDF already required for PDFs. |
| **Alternatives** | `html2text`/`markdownify` — less control over RBI classes/wrappers and anchor handling; OCR on PDFs — unnecessary for digital PDFs; LLM summarisation — risks changing regulatory wording. |
| **Implementation** | `html_dom_to_markdown_blocks`, `_inline_to_markdown`, `_strip_top_pdf_header`, `extract_clean_pdf_text`, `build_synthetic_metadata_card`; `_strip_anchor_tokens` in runner produces plain text without links/anchors. |
| **Data** | Processed **694** documents: **605** active (HTML_PRIMARY/HTML_COVER_PLUS_PDF) and **89** withdrawn; **24** cover+PDF enclosures; **1** metadata card. Final Markdown total **9.41 MB** (active 7.12 MB, withdrawn 2.29 MB). |
| **Output** | `body_md` and plain text passed to the assembler; PDF page count recorded in packet. |
| **Verification** | Markdown starts with title/frontmatter, contains numbered sections and links; withdrawn banner present; PDF-appended docs contain page markers; no empty Markdown files; metadata card contains required fields. |

### Step 10 — Preprocessing: Markdown and JSON assembly (`markdown_assembler.py`)

| Topic | Explanation |
| :--- | :--- |
| **Step** | Expands anchors into full table/image blocks, adds frontmatter and withdrawn warning, writes `.md` and `.json` atomically. |
| **Purpose** | Produce one human-readable Markdown file and one self-contained machine packet per document. |
| **Logic** | Replace `[[TABLE_REF]]` with comment + Markdown table + optional summary; replace `[[IMAGE_REF]]` with comment + label + relative image link + notes; build YAML frontmatter from task metadata; add `> [!WARNING]` for withdrawn; compute SHA-256; write temp then replace; build `PreprocessedDocument` dataclass and write JSON. |
| **Libraries** | `PyYAML` (frontmatter), `json`, `hashlib`, `os`, `pathlib`, dataclasses. |
| **Selection** | Atomic writes prevent partial files; JSON packet is the stable contract to Stage 3; relative image links work in editors. |
| **Alternatives** | Only JSON — hard for humans to inspect; only Markdown — requires reparsing metadata; writing directly without temp file — risks corruption on crash. |
| **Implementation** | `assemble_and_save_document`; `_atomic_write_text`; frontmatter includes `doc_uid`, `circular_id`, lifecycle, year, dates, numbers, title, department, URLs, strategy, watermark flag and counts. |
| **Data** | **694** Markdown files (**9.41 MB**) and **694** JSON packets (**21.88 MB**): active JSON 16.13 MB, withdrawn JSON 5.76 MB. |
| **Output** | `data/processed/markdown/<active|withdrawn>/<doc_uid>.md`, `data/processed/json/<active|withdrawn>/<doc_uid>.json`. |
| **Verification** | Every task has both `.md` and `.json`; JSON parses; no unresolved anchors; frontmatter fields present; `content_sha256` matches file content; Markdown/JSON counts match checkpoint. |

### Step 11 — Preprocessing: checkpointing, logging and PostgreSQL load (`checkpoint.py`, `pg_loader.py`)

| Topic | Explanation |
| :--- | :--- |
| **Step** | Tracks progress, writes audit reports, writes logs and loads packets into PostgreSQL. |
| **Purpose** | Makes preprocessing resumable, auditable and queryable in the main database. |
| **Logic** | Before processing, skip documents whose checkpoint is `PREPROCESSED`/`DB_SAVED` and whose Markdown exists non-empty. After success, atomic update of checkpoint + per-doc report. PostgreSQL loader creates database/schema, then for each packet upserts `circulars`, replaces `circular_images` and `circular_tables`, upserts `preprocessing_checkpoints`, commits, then marks `DB_SAVED`. |
| **Libraries** | `sqlite3` (not here), `psycopg2` for PostgreSQL, `PyYAML`/`json`, Python `logging`, `hashlib`. |
| **Selection** | PostgreSQL is the single source of truth; transactional upserts are idempotent; JSON checkpoint gives fast resume without DB query. |
| **Alternatives** | Load directly from raw HTML without packets — couples parsing and DB; append-only inserts — duplicates on rerun; using only DB checkpoints — less convenient offline/resume. |
| **Implementation** | `CheckpointManager` (`is_preprocessed`, `mark_preprocessed`, `mark_db_saved`, `mark_failed`); `load_json_packets_to_pg`; `upsert_document`; `ensure_database_and_schema`; schema creates views `active_notifications_preprocessed`, `withdrawn_circulars_preprocessed`. |
| **Data** | Checkpoint records **694**, all `DB_SAVED`; per-doc reports **694**; ingestion reports **605** in `data/checkpoints/reports/`. Loaded tables currently hold **689** documents, **43** images, **453** tables, **689** checkpoints (5 withdrawn packet files were removed in a dedupe cleanup, backup exists). |
| **Output** | `data/processed/checkpoints/preprocess_checkpoint.json`, `data/processed/checkpoints/reports/<doc_uid>.json`, `logs/preprocessing.log`, PostgreSQL pre-vector tables. |
| **Verification** | Rerun log shows `SKIP (Already Preprocessed)`; DB counts match packets; image/table rows match JSON counts; checkpoint statuses expected; SQL summary line shows `failed=0`. |

### Step 12 — Stage 3: document selection, metadata validation and LOADED (`run_pipeline.py`, `document_loader.py`, `metadata.py`, `cleaning.py`, `orchestrator.py`)

| Topic | Explanation |
| :--- | :--- |
| **Step** | Discovers Stage-2 packets for the requested scope, validates metadata, ensures a `circulars` row exists, records `LOADED`, and provides conservative cleaning. |
| **Purpose** | Feed the storage pipeline only from validated, existing preprocessing artifacts and keep metadata consistent. |
| **Logic** | Build ordered doc list from catalogues → keep docs whose JSON and Markdown exist → filter by scope/limit/circular IDs → open `DocumentRecord` → if `circulars` row absent, insert from packet → validate required (`doc_uid`, `title`, `lifecycle_status`, `year`) and recommended fields without inventing data → stage ledger row. `cleaning.py` normalizes line endings, `&nbsp;`, non-breaking spaces, zero-width chars, trailing spaces and 3+ blank lines. |
| **Libraries** | `psycopg2`, `json`, `re`, `pathlib`; standard library only for loader/metadata/cleaning. |
| **Selection** | Artifact-based selection means the DB cannot silently process missing files; metadata is never fabricated. |
| **Alternatives** | Scan raw HTML directly — skips proven preprocessing contract; trust filenames without existence checks — causes broken docs; aggressive text cleaning — would risk changing legal wording. |
| **Implementation** | `discover()`; `build_metadata()` / `validate_metadata()`; `_ensure_document_row()` uses `pg_loader.upsert_document()`; `Orchestrator._stage("LOADED")`; `clean_text()` later applied during PREPROCESSED. |
| **Data** | Current selection universe: **689** loaded docs (605 active, 84 withdrawn; 2025: 276, 2026: 413). `LOADED` ledger has **1,390** successful attempts across history, avg ~16 ms. One metadata warning recorded for `withdrawn_supervision_1` (missing circular_id/source_url/pdf_url). |
| **Output** | `DocumentRecord` list; validated metadata; `circulars` rows; `pipeline_stage_runs` entries. |
| **Verification** | Every selected doc appears in `circulars`; no missing required metadata warnings except documented case; stage run shows `SUCCESS`; logs show selected count and metadata warnings. |

### Step 13 — Stage 3: image tracking, cleaning and PREPROCESSED (`image_tracking.py`, `llm_client.py`, `cleaning.py`)

| Topic | Explanation |
| :--- | :--- |
| **Step** | Processes each image with fallback methods, writes boundary markers into Markdown and writes enhanced Markdown + `image_extractions`. |
| **Purpose** | Make images auditable with explicit start/end markers and try cheap-to-expensive extraction without blocking the pipeline. |
| **Logic** | For each image: assign number → check local file exists → try methods in `IMAGE_METHODS` order (default `rapid_latex_ocr`, `vlm_gemini`, `context_only`) → `vlm_gemini` limited by per-doc budget (`IMAGE_MAX_VLM`, default 60) and uses Gemini keys first then OpenRouter via `KeyRotator` → record every attempt → wrap image block with `<!-- IMAGE_START ... -->` ... `<!-- IMAGE_END ... -->`; failed/offline images get a note, never invented text. Then `clean_text()` runs and enhanced Markdown is written atomically; image records replace DB rows. |
| **Libraries** | `rapid_latex_ocr` (optional), `google-genai` (Gemini VLM), `requests` (OpenRouter), `Pillow`, `re`, `threading`. |
| **Selection** | Local OCR first (free/fast), paid VLM only when needed, context-only fallback guarantees completion; lock prevents concurrent model calls. |
| **Alternatives** | Always use VLM — unnecessary cost; only context text — weak retrieval for diagrams; OCR-only — misses complex figures/formulas without LaTeX. |
| **Implementation** | `ImageTracker.process_document`, `process_image`, `_wrap_markdown`; `LLMClient.describe_image` with `KeyRotator`; `repository.replace_image_extractions`. Resume: if enhanced Markdown exists non-empty and `--force` not set, stage is skipped (`SKIPPED`). |
| **Data** | **43** images processed: **17** `OK` with method `vlm_gemini`, **26** `OFFLINE_ONLY` with `context_only`, **0 FAILED**. **694** enhanced Markdown files exist (605 active 7.14 MB, 89 withdrawn); `PREPROCESSED` has **682** successful attempts, avg ~44 ms. |
| **Output** | `data/processed/markdown_enhanced/<active|withdrawn>/<doc_uid>.md`; rows in `image_extractions`; stage details with `images_ok`/`images_failed`. |
| **Verification** | `image_extractions` count = `circular_images` count (43); every row has start/end boundary numbers; statuses only `OK`/`OFFLINE_ONLY`; enhanced Markdown contains paired `IMAGE_START`/`IMAGE_END`; resume skips existing files. |

### Step 14 — Stage 3: chunking (`chunking.py`)

| Topic | Explanation |
| :--- | :--- |
| **Step** | Splits enhanced Markdown into atomic units and packs them into token-bounded chunks with overlap. |
| **Purpose** | Create retrieval-sized pieces that stay under the model's token window while preserving tables, formulas, images and section context. |
| **Logic** | 1) Count tokens with BGE-M3 tokenizer (fallback tiktoken, then heuristic). 2) Parse Markdown into units: heading, prose, table, formula (`$$...$$`), image block. 3) Split oversized tables by rows with repeated header + separator (heading gets `(table part i/n)`). 4) Split oversized prose by line/sentence. 5) Enforce hard token cap (word split last resort). 6) Greedy pack up to `CHUNK_MAX_TOKENS` (800). 7) On overflow, flush chunk and prepend tail of previous chunk's prose only: `CHUNK_OVERLAP_TOKENS` (140) decoded tokens. 8) Oversized atomic units become own chunk. 9) Type = `table`/`formula`/`prose`/`mixed`. 10) Drop tiny trailing prose below `CHUNK_MIN_TOKENS` (40) when previous chunks exist. 11) Renumber 1..N; compute SHA-256 and image numbers. |
| **Libraries** | `transformers.AutoTokenizer` (BAAI/bge-m3), `tiktoken` (fallback), `re`, `hashlib`, `dataclasses`. |
| **Selection** | Uses the exact embedding tokenizer so counts and overlap are true model tokens, not word estimates; structure-aware splitting protects tables/formulas/images. |
| **Alternatives** | Fixed character/word splitting — can cut tables/rows and miscount tokens; LangChain recursive splitter — less control over RBI tables/images; semantic chunking via LLM — costly and slower; sentence embedding segmentation — extra model cost. |
| **Implementation** | `TokenCounter`, `_to_units`, `_split_oversized_tables`, `_split_table`, `_split_oversized_units`, `_split_prose`, `_enforce_token_cap`, `chunk`, `chunk_to_row`; writes JSONL + `replace_chunks`; resume if JSONL exists non-empty. |
| **Data** | **3,510** chunks: prose **2,802**, mixed **430**, table **278**, formula **0**. Token counts: min **109**, avg **778**, max **987**; **371** chunks under 512; **3,139** in 512–1,024; **0** over 1,024. Largest doc `active_12815` = 257 chunks. Files: active JSONL 9.93 MB, withdrawn 3.16 MB. `CHUNKED` ledger: **697** successes, avg ~167 ms. |
| **Output** | `data/processed/chunks/<active|withdrawn>/<doc_uid>.jsonl` and rows in `circular_chunks` (without embeddings yet). |
| **Verification** | Unique contiguous `chunk_index` per doc; no empty chunks; metadata fields present; max tokens < 1,024; chunk count matches JSONL line count and `pipeline_stages.chunk_count`; tables remain valid Markdown with repeated headers. |

### Step 15 — Stage 3: embedding (`embeddings.py`)

| Topic | Explanation |
| :--- | :--- |
| **Step** | Converts every chunk into a 1024-dimensional float vector using local BGE-M3, with caching, batching and validation. |
| **Purpose** | Create numeric meaning representations for future semantic search without API cost. |
| **Logic** | Load model once per process (`SentenceTransformer`, pinned revision, device cpu) → validate real output dimension == `EMBED_DIM` (1024) → resolve commit hash revision → for each chunk build cache key `<model>|rev=<revision>|dim=<dim>|<sha256>` → cache hit reused; misses deduplicated by hash → encode batches of 16 with `normalize_embeddings=True` → validate length/finiteness → save valid vectors to SQLite cache and update DB `embedding` + provenance (`embedding_model`, `embedding_dim`, `embedding_revision`, `embedded_at`). Inference guarded by lock; batch failure retries one-by-one. |
| **Libraries** | `sentence-transformers`, `torch` (CPU), `transformers`, `numpy`, `sqlite3`, `threading`. Optional remote path via `google-genai`/`requests`. |
| **Selection** | BGE-M3 is free, local, multilingual, 1024-d, MIT-licensed, strong retrieval quality and supports a 1024-token window matching chunk size (max chunk 987). Local execution avoids API keys/cost and makes results reproducible. |
| **Alternatives** | Paid Gemini/OpenAI embeddings — recurring cost, keys, quota, network dependency; smaller MiniLM models — faster but weaker multilingual/regulatory retrieval; hash/TF-IDF vectors — no semantic similarity; running model per worker — memory blow-up. |
| **Implementation** | `EmbeddingCache`, `LocalBackend`, `Embedder.embed`; `repository.set_embeddings`; shared embedder across workers; cache file `data/processed/checkpoints/embedding_cache.sqlite`. Resume skips when DB embeddings ≥ chunk count and not forced. |
| **Data** | **3,510** chunks embedded = **3,510** vectors, all `BAAI/bge-m3`, dim **1024**, revision recorded for all; **0** missing. Cache holds **3,283** rows. `EMBEDDED` ledger: **693** successes, avg **400,805 ms** (~6.7 min per successful attempt), max ~54.8 M ms. First load log confirms `max_seq_length=1024`. |
| **Output** | `embedding` + provenance columns in `circular_chunks`; rows in `embedding_cache.sqlite`. |
| **Verification** | All chunks have non-null `embedding`; `vector_dims(embedding) = 1024`; model equals `BAAI/bge-m3`; revision non-null and not `unresolved`; vector norm within 0.01 of 1; rerun over unchanged chunks makes no model calls. |

### Step 16 — Stage 3: storage, schema and migrations (`repository.py`, `db.py`, `schema.sql`)

| Topic | Explanation |
| :--- | :--- |
| **Step** | Applies schema, writes all rows, manages indexes and safe dimension migrations, and marks STORED. |
| **Purpose** | Keep a consistent, queryable, versioned knowledge base with vectors, keyword index and full provenance. |
| **Logic** | `ensure_schema()` applies preprocessing schema then pipeline schema with `vector({EMBED_DIM})` substitution → `_migrate()` adds missing provenance columns and, if column dimension differs from config, drops HNSW index, converts column with `USING NULL`, clears provenance, rebuilds index and resets stage counters to `CHUNKED` → repositories write image extractions, chunks, embeddings and stage rows in transactions → STORED stage-run row records output ref `circular_chunks`. |
| **Libraries** | `psycopg2` (`psycopg2.extras.Json`), PostgreSQL 18 + `pgvector` inside Docker. |
| **Selection** | PostgreSQL + pgvector gives relational joins, JSONB, full-text `tsvector` and vector HNSW search in one place; Docker makes the setup reproducible. |
| **Alternatives** | FAISS/Chroma/Qdrant vector-only stores — separate system and no relational metadata; SQLite — not suitable for server concurrency/pgvector; storing vectors in files — slow and unsafe. |
| **Implementation** | Tables: `circulars`, `circular_images`, `circular_tables`, `image_extractions`, `circular_chunks`, `pipeline_stages`, `pipeline_stage_runs`, `preprocessing_checkpoints`; views for active/withdrawn. `circular_chunks` has `embedding vector(1024)`, HNSW index (`vector_cosine_ops`), generated `tsv` (`to_tsvector('english', chunk_text)`) with GIN index, unique `(doc_uid, chunk_index)`. |
| **Data** | **8** tables + **2** views; **689** docs, **3,510** chunks, **3,510** embeddings, **43** images, **453** tables, **43** image extractions. `circular_chunks` content hash and chunk metadata populated. No failed stage runs. |
| **Output** | PostgreSQL database `rbi_circulars` in container `rbi-pgvector` (host port 5433); `pipeline_stages.stage = STORED` before verification. |
| **Verification** | `\dt` shows 8 tables and 2 views; chunk count = embedded count; 0 null embeddings; indexes present; schema log line `Pipeline schema verified (vector dim=1024).`; stage-run rows have SUCCESS and timing. |

### Step 17 — Stage 3: verification (`verification.py`, `run_pipeline.py`)

| Topic | Explanation |
| :--- | :--- |
| **Step** | Runs 15 database quality checks for the selected documents and writes a Markdown report; marks documents VERIFIED. |
| **Purpose** | Prove storage is complete and consistent before the stage is treated as finished. |
| **Logic** | SQL checks: documents present; no orphan chunks; no empty chunks; unique/contiguous indices; chunk metadata present; embeddings present/1024-d/model consistent/provenance dim correct/revision recorded/normalized; image boundary numbers present; stage counters match actual counts; chunks join to `circular_id`. CLI writes report, logs summary, sets `VERIFIED`, exits 0 only when all pass. |
| **Libraries** | `psycopg2`, standard SQL; Markdown rendering in Python. |
| **Selection** | Verification queries the DB directly instead of trusting in-memory state; checks align with concrete failure modes found during development (wrong dims, missing embeddings, stale counters). |
| **Alternatives** | Only checking exit codes/logs — misses data corruption; unit tests on mocked DB — does not validate actual stored corpus; external observability tool — overkill for this stage. |
| **Implementation** | `verify(conn, doc_uids)`, `to_markdown(rep)`; `run_pipeline.py` logs stage-run snapshot by status, report path and `Overall verification: PASS/FAIL`; in `--verify-only` mode every selected doc is marked VERIFIED, otherwise only docs whose processing result is OK. |
| **Data** | Latest full report: **688 docs, 3,509 chunks, 0 failed images, 15/15 PASS**; latest targeted rerun: **6 docs, 105 chunks, PASS**. Current live DB has **689 docs / 3,510 chunks**, all embedded and all `VERIFIED`; the single chunk without `circular_id` belongs to the `withdrawn_supervision_1` metadata card. |
| **Output** | `data/processed/checkpoints/reports/storage_verification_<YYYYMMDD_HHMMSS>.md` (21 reports so far); log lines in `logs/pipeline.log`; `pipeline_stages.stage = VERIFIED`. |
| **Verification** | Report shows PASS for every check; totals match direct SQL counts; `FAILED` stage-run count = 0; statistics (min/avg/max tokens, model, dim) confirm expected values. |

### Step 18 — Cross-cutting: orchestration, parallelism, checkpoints, logging (`orchestrator.py`, `checkpoint.py`, `logging_utils.py`)

| Topic | Explanation |
| :--- | :--- |
| **Step** | Coordinates all Stage-3 steps per document, runs workers, records every attempt, handles resume and errors. |
| **Purpose** | Make long embedding runs resumable, auditable, isolated and reasonably fast on CPU. |
| **Logic** | `process_document` opens own DB connection and runs LOADED→PREPROCESSED→CHUNKED→EMBEDDED→STORED with context-managed stage runs (`RUNNING`→`SUCCESS`/`FAILED`). `run()` uses `ThreadPoolExecutor` when workers > 1. Startup marks stale `RUNNING` rows `ABANDONED`. Resume uses artifacts (enhanced file, JSONL, DB embedding count). Stage labels are monotonic. Per-document errors are caught and reported without stopping others. |
| **Libraries** | `concurrent.futures`, `threading`, `logging`, `time`, `contextlib`, Python stdlib. |
| **Selection** | Document-level threading parallelizes I/O/chunking/SQL while one shared locked model avoids loading 2.2 GB model multiple times. Artifact-based resume survives crashes even if stage labels lag. |
| **Alternatives** | Multiprocessing — duplicates model memory; sequential only — slow for hundreds of docs; trusting only stage labels — fragile after crashes; Celery/queue system — unnecessary complexity for local single-machine runs. |
| **Implementation** | `Orchestrator._stage`, `_skip_stage`, `process_document`, `run`, `close`; `PipelineCheckpoint` thread-safe JSON with monotonic stage update (`STAGE_ORDER`); `repository.start_stage_run`/`finish_stage_run`/`close_stale_stage_runs`; `setup_logger()` writes `logs/pipeline.log` + stdout. |
| **Data** | Ledger: **6,942** stage runs — **4,844 SUCCESS**, **2,090 SKIPPED**, **8 ABANDONED**, **0 FAILED**. Successful averages: LOADED **16 ms**, PREPROCESSED **44 ms**, CHUNKED **167 ms**, EMBEDDED **400,805 ms**, STORED **11 ms**. Stage status: all **689** docs `VERIFIED`. |
| **Output** | `pipeline_stage_runs`, `pipeline_stages`, `data/processed/checkpoints/pipeline_stages.json`, `logs/pipeline.log`. |
| **Verification** | Ledger shows no `RUNNING` leftovers after runs; no FAILED rows; report and log summary match DB; rerun over unchanged documents produces mostly SKIPPED runs and finishes quickly. |

---

## 6. Key decision deep-dives

### 6.1 Chunking

| Question | Actual implementation |
| :--- | :--- |
| **What chunking method?** | Structure-aware greedy packing of atomic units (heading/prose/table/formula/image) using exact BGE-M3 tokens, with prose-only overlap from previous chunk. |
| **Chunk size?** | `CHUNK_MAX_TOKENS=800` target body; `CHUNK_OVERLAP_TOKENS=140` (~17.5%); `CHUNK_MIN_TOKENS=40`. |
| **Actual outcome?** | 3,510 chunks; min 109 / avg 778 / max 987 tokens; 3,139 of 3,510 in 512–1,024 band; 0 above 1,024. |
| **Why 800 / 140?** | Fits inside BGE-M3 context (`max_seq_length=1024`): 800 body + 140 overlap = 940 worst case, below 1,024 even before accounting for tokenizer quantization. 140 ≈ 17.5% keeps enough context across boundaries; 40 removes unhelpful tiny trailing prose. |
| **Oversized table handling?** | Split by data rows; header + separator repeated in each part; heading marked `(table part i/n)`. |
| **Alternatives considered / not used?** | Word-count or fixed-character splitting (token mismatch, cuts tables); LangChain recursive splitters (less control over images/tables); semantic/LLM chunking (costly, non-deterministic); no overlap (loses boundary context). |
| **Effect on retrieval (why it matters)?** | Chunks under the model limit are embedded without truncation. Overlap preserves sentences spanning boundaries. Tables keep headers with every row slice so a retrieved slice is understandable. Section headings and image numbers let a future answer cite context. Prefixing 140 tokens means a chunk can reach 940, still safe. |

### 6.2 Embeddings and vector storage

| Question | Actual implementation |
| :--- | :--- |
| **Model** | `BAAI/bge-m3`, local CPU, 1024 dimensions, revision pinned `5617a9f61b028005a4858fdac845db406aefb181`. |
| **Why this model?** | Free (MIT), open-source, multilingual (English + Hindi etc.), 8,192-token context, strong retrieval quality, runs offline, deterministic. |
| **Why local?** | No API cost or keys, reproducible, cache reusable, no quota; all 3,510 vectors produced locally. |
| **Normalisation?** | `normalize_embeddings=True` (L2 = 1), verified within 0.01 norm. Cosine distance used by HNSW index. |
| **Caching?** | SQLite keyed by `model|rev|dim|content_sha256`; current cache 3,283 rows; unchanged chunks never re-embedded. |
| **Alternatives not used?** | Paid Gemini/OpenAI embeddings (cost, keys, network); OpenAI `text-embedding-3` (cost); smaller MiniLM (weaker multilingual/domain quality); TF-IDF/BM25-only (no semantic recall); FAISS/Chroma/Qdrant (separate store, no relational metadata/joins). |
| **How stored?** | `circular_chunks.embedding vector(1024)` with HNSW cosine index, provenance columns, and generated `tsv` keyword index. |
| **Effect on retrieval?** | Vectors are ready for cosine similarity search; metadata columns allow filters by lifecycle/year/circular; provenance prevents mixing models. Actual search is not implemented yet. |

### 6.3 Extraction, OCR, table and cleaning decisions

| Area | Implemented method | Why chosen | Alternatives and why not used |
| :--- | :--- | :--- | :--- |
| **HTML parsing** | `BeautifulSoup` DOM walk with RBI-specific class handling | Readable code, handles malformed RBI HTML, preserves order/links | `lxml`/XPath faster but stricter, `html2text` less control over wrappers and anchors |
| **PDF text** | PyMuPDF `get_text("blocks")`, sorted by position, footer page numbers dropped | Fast, single dependency for PDF validate + text, no OCR needed for digital PDFs | `pdfplumber` installed but unused; `pdfminer` slower; OCR overkill for digital text |
| **Image filtering** | Skip known UI icon names, `APDF_` links, `<45×45px` | Removes site clutter, keeps diagrams | No ML classifier needed for 43 images; manual review unnecessary |
| **OCR / image text** | Order: `rapid_latex_ocr` → optional `vlm_gemini` → `context_only` | Cheap/local first, paid VLM only if needed, guarantees completion | Local heavyweight VLM (Aya-Vision/Ollama) — not configured; pure OCR — weak on diagrams; always VLM — cost |
| **Tables** | Deterministic 2D unfold of `rowspan`/`colspan` + clean HTML + Markdown + JSON | Works offline, preserves spans and rows, suitable for 453 tables | `pandas.read_html` — poor layout/span handling; `pdfplumber.extract_tables` — only PDFs; LLM table agent — hook exists but not used (`AGENT_REASONED` = 0) |
| **Cleaning** | Conservative whitespace/Unicode normalization only | Never alters legal wording | Aggressive regex/LLM cleanup — risks changing regulatory meaning |
| **Watermark** | Detect CSS `Withdrawn` URL and flag | Keeps audit signal without deleting content | Removing styling/OCR removal not implemented; HTML copy is source of truth |
| **Metadata** | Carry Stage-2 fields; validate, never invent | Traceability; missing values remain missing | LLM metadata extraction — hallucination risk; leaving blank without validation — silent gaps |

### 6.4 Library inventory

| Library | Used in | Purpose | Alternative / reason not used |
| :--- | :--- | :--- | :--- |
| `requests` | Stage 1 scripts, image download, OpenRouter | HTTP with session cookies, headers and timeouts | `httpx`/`urllib` — requests is simple and supports sessions needed for WAF |
| `BeautifulSoup` | Stage 1 scripts, `image_extractor`, `table_extractor`, `text_cleaner` | Parse and walk HTML DOM | `lxml`/XPath faster but less forgiving; regex-only fragile on HTML |
| `pymupdf` | Stage 1 active/withdrawn, `text_cleaner` | Validate PDF, extract blocks/text | `pdfplumber` unused in code; `pdfminer` slower |
| `pdfplumber` | Listed in requirements only | Available PDF table alternative | Not imported; current PDF extraction uses PyMuPDF |
| `Pillow` | `image_extractor`, `llm_client` | Open images, check dimensions/format | `cv2` heavier; standard library cannot inspect many image formats |
| `PyYAML` | `markdown_assembler` | Write YAML frontmatter | Manual string building error-prone |
| `psycopg2-binary` | `pg_loader`, `db`, `repository`, `verification` | PostgreSQL driver, transactions, JSONB | `SQLAlchemy` ORM unnecessary; `asyncpg` async not needed |
| `sqlite3` (stdlib) | Ingestion and embedding cache | Catalogue DB and vector cache | PostgreSQL for small local caches is heavy |
| `torch` (CPU) | Embeddings | Tensor engine for BGE-M3 | GPU build unnecessary on current machine; CPU works |
| `sentence-transformers` | `embeddings.py` | Load/run BGE-M3 easily | Raw `transformers` requires manual pooling/normalization |
| `transformers` | `chunking.py` | `AutoTokenizer` exact token counts | `tiktoken` is proxy only, not exact for BGE-M3 |
| `tiktoken` | `chunking.py` fallback | Fallback tokenizer if HF tokenizer unavailable | Different tokenizer from model; used only as fallback |
| `numpy` | Embeddings/cache | Float arrays, finiteness checks | Pure Python lists slower/looser |
| `google-genai` | `llm_client.py` | Optional Gemini VLM and legacy embedding path | Paid/optional; local BGE-M3 is default |
| `rapid_latex_ocr` | `image_tracking.py` optional import | Local LaTeX OCR first choice | Not installed in current environment; VLM used for 17 images |
| `python-dotenv` | Config modules | Load `.env` settings | Hardcoding secrets/config avoided |
| `concurrent.futures` (stdlib) | Ingestion, orchestrator | Thread pools for polite fetching and document workers | Multiprocessing duplicates model/DB setup |

---

## 7. Implemented vs not implemented

### 7.1 Implemented

- Active notification ingestion with dual HTML + PDF preservation and WAF-safe sessions.
- Withdrawn circular catalogue scraping, detail scraping and raw HTML/PDF archiving.
- Scope/year selection, source routing (`HTML_PRIMARY`, `HTML_COVER_PLUS_PDF`, `METADATA_CARD`).
- Image extraction, noise filtering, watermark detection, context capture, anchors.
- Deterministic table extraction with merged-cell unfolding to Markdown/HTML/JSON.
- Optional agent hook with offline fallback.
- Verbatim HTML→Markdown conversion, PDF text append, synthetic metadata cards.
- Markdown + JSON packet assembly with frontmatter, warning banner and atomic writes.
- Preprocessing checkpoints, per-document reports and PostgreSQL pre-vector load.
- Document discovery, metadata validation, conservative cleaning.
- Image tracking with ordered fallback methods and `IMAGE_START`/`IMAGE_END` markers.
- Token-aware structure-preserving chunking with exact BGE-M3 tokenizer and overlap.
- Local BGE-M3 embeddings with SQLite cache, provenance and dimension guard.
- PostgreSQL/pgvector storage with HNSW + GIN `tsvector` indexes and safe migrations.
- 15 automated storage verification checks and Markdown reports.
- Stage ledger, stale-run cleanup, resumability, parallelism and logging.

### 7.2 Not implemented yet

| Feature | Current status |
| :--- | :--- |
| Retrieval (query embedding, vector search, keyword search, hybrid fusion) | **Not implemented.** Only prepared data exists (`circular_chunks.embedding`, `tsv`, HNSW, metadata). |
| Reranking | **Not implemented.** No reranker code or model. |
| Answer generation / chat UI | **Not implemented.** No user-question pipeline. |
| Retrieval/answer evaluation | **Not implemented.** No gold question set or metrics code. |
| Agent-based complex-table reasoning in preprocessing | Hook exists, but **0 tables** used `AGENT_REASONED`; all were deterministic. |
| Local `rapid_latex_ocr` image OCR | Optional method exists but not installed/used; 17 images handled by `vlm_gemini`, 26 by `context_only`. |
| Automatic watermark removal | Not implemented; watermark is detected/flagged only. |
| PDF-only / full historical withdrawn corpus (all 10,800) | Only 2025–2026 scope processed (689 loaded docs). |

---

## 8. Final summary

- The project currently has a working **ingestion → preprocessing → chunking → local embedding → verified PostgreSQL/pgvector storage** pipeline.
- Every stage is modular, file-backed and database-backed, with idempotent writes, runtime resume, per-document error isolation and a full attempt ledger.
- The stored corpus contains **689 documents** and **3,510 fully embedded 1024-d chunks** from `BAAI/bge-m3`, with **453 tables**, **43 images**, and **15/15 PASS** verification checks on the latest reports.
- The vector and keyword indexes are ready for future retrieval, but **retrieval, reranking and answer generation are not part of the current implementation**.
