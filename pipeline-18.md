# RBI Circulars Chatbot — Complete Project & Pipeline Guide

**Document date:** 18 December 2026  
**Audience:** both technical and non-technical readers.  
**Scope documented:** everything implemented in this repository as of this date.  
**Important boundary:** the implemented system finishes at **prepared text + searchable chunks + embeddings stored in PostgreSQL/pgvector + automated verification**. The chat/retrieval/answer-generation part is **not implemented yet** and is not described here.

---

## Table of contents

1. [The project in simple words](#1-the-project-in-simple-words)
2. [Glossary — every important term explained simply](#2-glossary--every-important-term-explained-simply)
3. [What has been built (big picture)](#3-what-has-been-built-big-picture)
4. [One-time project setup — step by step](#4-one-time-project-setup--step-by-step)
5. [Project files and folders — what everything is for](#5-project-files-and-folders--what-everything-is-for)
6. [Stage 1 — Raw Ingestion and Archiving](#6-stage-1--raw-ingestion-and-archiving)
7. [Stage 2 — Modular Preprocessing](#7-stage-2--modular-preprocessing)
8. [Stage 3 — Chunking, Embedding and Storage](#8-stage-3--chunking-embedding-and-storage)
9. [Reliability: checkpoints, resume, logging and parallelism](#9-reliability-checkpoints-resume-logging-and-parallelism)
10. [Database schema and data model](#10-database-schema-and-data-model)
11. [Configuration reference (.env settings)](#11-configuration-reference-env-settings)
12. [Complete runbook — all commands in order](#12-complete-runbook--all-commands-in-order)
13. [How to verify and cross-check every stage](#13-how-to-verify-and-cross-check-every-stage)
14. [Expected outputs at each stage](#14-expected-outputs-at-each-stage)
15. [Troubleshooting and frequently asked questions](#15-troubleshooting-and-frequently-asked-questions)
16. [Current verified state](#16-current-verified-state)
17. [Summary of what was built and why](#17-summary-of-what-was-built-and-why)

---

## 1. The project in simple words

### 1.1 What is RBI?

The **Reserve Bank of India (RBI)** is India's central bank. It publishes rules and instructions for banks and financial institutions as documents called **circulars** and **notifications**. These documents are published on the RBI website as web pages (HTML) and as PDF files.

### 1.2 What is the problem?

RBI circulars are not neat plain text. They are messy:

- A web page contains website menus, buttons and scripts around the actual circular.
- A circular may be split between a short web page and a long PDF attachment.
- Tables contain merged cells that are hard for computers to read.
- Images contain formulas, diagrams and flowcharts.
- Some circulars are **active**; older ones are **withdrawn** (cancelled) and must be clearly marked as such.
- The same RBI content can be huge (hundreds of pages) and spread across different years.

A future question-answering chatbot needs clean, searchable material. It cannot directly use messy web pages.

### 1.3 What does this project do?

The project takes the raw RBI material and turns it into a clean, reliable, searchable knowledge base. Think of it like preparing a big library:

1. **Collect the books** (raw HTML and PDF files from RBI) — **Stage 1**.
2. **Clean and organise each book** — remove website clutter, save pictures separately, fix how tables are described, convert to clean readable Markdown, and mark withdrawn documents clearly — **Stage 2**.
3. **Cut the books into index cards, create a "meaning fingerprint" for each card, save them in a database, and double-check everything** — **Stage 3**.

The "meaning fingerprints" are called **embeddings** or **vectors**. They let a future chatbot find relevant text by *meaning*, not only by matching exact words. For example, a search for "capital rules for banks" can find a paragraph that says "minimum capital requirements" even if the exact words differ.

### 1.4 What is NOT built yet?

The system does **not** yet take a user question and produce a chat answer. That would require retrieval, reranking and answer generation. Those are intentionally out of scope for this document.

### 1.5 How is the project organised in three stages?

| Stage | Simple description | Main command/scripts |
| :--- | :--- | :--- |
| **Stage 1 — Raw Ingestion** | Download and archive raw RBI HTML and PDF files plus catalogues | `ingest_notifications.py`, `extract_withdrawn_circulars.py`, `scrape_circular_details.py`, `download_all_contents.py` |
| **Stage 2 — Preprocessing** | Turn raw files into clean Markdown + JSON packets + PostgreSQL tables | `run_preprocessing.py` + `src/preprocessing/` |
| **Stage 3 — Storage Pipeline** | Cut text into chunks, generate local AI embeddings, store in PostgreSQL/pgvector, verify | `run_pipeline.py` + `src/pipeline/` |

All three stages can be run independently.

### 1.6 What is currently covered?

- **Active notifications** from **2025–2026** that have HTML.
- **Withdrawn circulars** from **2025–2026**.
- Latest verified database (17 Dec 2026): **688 documents**, **3,509 chunks**, all embedded with the local `BAAI/bge-m3` model (1024-dimensional vectors), **15/15 verification checks PASS**.

---

## 2. Glossary — every important term explained simply

You can skip this on first reading and return to it when you meet an unfamiliar word.

### 2.1 Web and RBI terms

| Term | Simple meaning |
| :--- | :--- |
| **Circular / Notification** | An official RBI instruction document. |
| **Active** | A circular currently in force. |
| **Withdrawn** | A circular that RBI has cancelled or replaced. Stored separately and marked with a warning. |
| **HTML** | The language web pages are made of. Contains text plus page structure. |
| **DOM** | The tree-like structure of an HTML page (headings, paragraphs, tables, images). Programs walk this tree to read the page. |
| **PDF** | A fixed-layout document format. Text can be extracted by tools like PyMuPDF. |
| **Boilerplate** | Website clutter (menus, search bars, forms, scripts) that is not part of the circular. |
| **CSS watermark** | A faint background image/text (for example "Withdrawn") set by a page's styling. |
| **Cover letter + PDF enclosure** | A short web page that mainly attaches a long PDF containing the real regulatory content. |
| **WAF (Web Application Firewall)** | RBI's security system that can block automatic downloads. The ingestion scripts behave politely (delays, browser-like session) to pass it. |
| **Sub-links** | Links inside a circular that point to other RBI documents. |
| **Anchor token (marker)** | A temporary placeholder like `[[IMAGE_REF: ...]]` or `[[TABLE_REF: ...]]` left exactly where an image/table was, so it can be replaced later with the full content. |
| **Markdown** | A simple plain-text format for writing formatted documents (`#` heading, `**bold**`, `|` tables). Easy to read and store. |
| **YAML frontmatter** | A small block of settings/metadata at the top of a Markdown file between `---` lines. |
| **Plain text** | Text with all formatting/links removed. |
| **Unicode / `\xa0` / `&nbsp;`** | Non-breaking space characters that look like spaces but can confuse processing. They are cleaned. |
| **Inline code / CLI / Terminal** | Typing commands into a text window (here, Windows PowerShell). |
| **CLI (Command Line Interface)** | A program controlled by typed commands and options instead of buttons. |

### 2.2 Data and file terms

| Term | Simple meaning |
| :--- | :--- |
| **JSON** | A structured text file format with `"key": value` pairs. Used for data packets/catalogues. |
| **JSONL** | JSON Lines: one JSON object per line in a file. Used for chunk audit files. |
| **CSV** | A spreadsheet-like text file with commas separating columns. |
| **SHA-256 / checksum / hash** | A short unique "fingerprint" computed from content. If content changes, the fingerprint changes. Used to detect changes and deduplicate work. |
| **Config / `.env` file** | A plain text file of settings (passwords, sizes, model names) kept separate from code. |
| **Environment variable** | A named setting available to programs, here loaded from `.env`. |
| **UTF-8** | Standard text encoding that supports all languages. |
| **Atomic write** | Writing to a temporary file first and then renaming it, so a crash never leaves a half-written file. |
| **Checkpoint** | A saved "progress marker" that lets a long job resume from where it stopped. |
| **Idempotent** | Running the same operation again gives the same result and does not duplicate data. |
| **Deterministic** | Follows fixed rules so the same input always produces the same output (no AI guesswork). |

### 2.3 Databases

| Term | Simple meaning |
| :--- | :--- |
| **SQLite** | A lightweight file-based database. Used for the raw ingestion catalogue (`data/rbi_withdrawn_circulars.db`). |
| **PostgreSQL** | A powerful database server used as the main knowledge base. |
| **Table / row / column** | A table is like a spreadsheet; each row is one record; columns are fields. |
| **Schema** | The blueprint of tables, columns, types and relationships. |
| **Primary key** | A column that uniquely identifies each row (for example `doc_uid`, `chunk_id`). |
| **Foreign key** | A column that links to another table's primary key (for example every chunk points to its document). |
| **Cascade delete** | When a parent document is deleted, its child rows are automatically deleted too. |
| **Transaction** | A group of database changes that either all succeed or all fail together. |
| **Commit** | Making the transaction's changes permanent. |
| **Upsert** | Insert a row; if it already exists, update it instead. |
| **Index** | A lookup aid that makes searches faster (like a book index). |
| **Migration** | A safe, automatic update of an existing database structure to a newer shape. |
| **JSONB** | PostgreSQL's binary JSON type, good for structured data. |
| **View** | A saved query that looks like a table but stores no data itself. |
| **`tsvector` / GIN index** | A prepared keyword-search representation of text and its fast index. Prepared for future keyword search. |
| **pgvector** | An add-on for PostgreSQL that stores and searches vectors (embeddings). |
| **HNSW index** | A fast similarity-search index provided by pgvector. |
| **psql** | PostgreSQL's command-line tool, used here inside Docker to run SQL. |
| **SQL** | The language used to query and modify relational databases. |
| **Docker** | Software that runs applications in isolated, ready-made boxes called containers. |

### 2.4 AI and embeddings terms

| Term | Simple meaning |
| :--- | :--- |
| **AI model / LLM** | A large language model that can read/write text or analyse images. |
| **VLM (Vision Language Model)** | An AI model that can look at an image and describe or transcribe it. |
| **LLM API** | A remote paid service you send text/images to. Optional in this project. |
| **API key** | A secret password for a paid AI service. Not required for embeddings in this project. |
| **OCR** | Optical Character Recognition — turning pixels of an image into text. |
| **LaTeX** | A text notation for mathematical formulas, e.g. `CRAR = Capital / RWAs`. |
| **Token** | A small piece of text (word, part-word, punctuation) that a model processes. Roughly 1 token ≈ ¾ of an English word. |
| **Tokenizer** | The tool that splits text into tokens and counts them. Here it is the BGE-M3 tokenizer so counts match the model exactly. |
| **Chunk** | A piece of a document (target up to 800 tokens) stored and embedded as one unit. |
| **Overlap** | Text repeated from the end of one chunk at the start of the next chunk (140 tokens here), so meaning is not lost at boundaries. |
| **Embedding / vector** | A list of numbers (here 1024 numbers) that represents the meaning of a piece of text. Similar meanings produce similar vectors. |
| **Dimension** | The number of numbers in a vector (BGE-M3 produces 1024). Mixing vectors of different dimensions or models is unsafe. |
| **Normalisation (L2)** | Scaling a vector so its "length" is 1. Makes cosine similarity and dot-product equivalent. |
| **Cosine similarity** | A measure of how similar two vectors' directions are (used to find similar text later). |
| **`BAAI/bge-m3`** | A free, open-source multilingual embedding model made by BAAI. Runs on your own computer; no API key or fee. |
| **Revision / commit hash** | A pinned version of the model so the same model version is used every time, keeping results reproducible. |
| **`sentence-transformers`** | Python library that runs embedding models such as BGE-M3 locally. |
| **Hugging Face cache** | The folder where the model is downloaded the first time and reused afterwards. |
| **tiktoken** | A fallback tokenizer library if the Hugging Face tokenizer cannot load. |
| **Cache** | A local store of already-computed results so unchanged text is not re-embedded. Here it is a SQLite file keyed by model, revision, dimension and text hash. |
| **Provenance** | Information about where a vector came from: model name, dimension, revision, timestamp. |
| **Q&A / RAG** | Retrieval-Augmented Generation — a future chatbot style that finds relevant text first and then writes an answer. Not part of this implementation. |

### 2.5 Project tooling terms

| Term | Simple meaning |
| :--- | :--- |
| **Python** | Programming language used for all scripts. |
| **Virtual environment (`venv`)** | A private folder of installed Python packages for this project only. |
| **pip** | Python's package installer. |
| **PyTorch (`torch`)** | The numerical engine that runs the embedding model; CPU version is used here. |
| **PyMuPDF** | Library that reads text/blocks from PDF files. |
| **pdfplumber** | Another PDF library available for table extraction. |
| **BeautifulSoup** | Library that parses HTML DOM. |
| **Pillow (PIL)** | Library that reads image dimensions/formats. |
| **psycopg2** | Python driver for PostgreSQL. |
| **PowerShell** | Windows command shell used in all examples. |

---

## 3. What has been built (big picture)

```
                RBI website
                     |
     +---------------+----------------+
     |                                |
Active notifications          Withdrawn circulars
(ingest_notifications.py)     (extract_withdrawn_circulars.py
     |                         + scrape_circular_details.py
     |                         + download_all_contents.py)
     v                                v
data/notifications/html,        data/html, data/pdfs,
data/notifications/pdfs         data/rbi_withdrawn_circulars.db
data/active_notifications.json  data/all_withdrawn_circulars.json
     \                               /
      \                             /
       v                           v
   Stage 2: run_preprocessing.py + src/preprocessing/
   source_router -> image_extractor -> table_extractor
        -> text_cleaner -> markdown_assembler -> checkpoint
        -> pg_loader (PostgreSQL pre-vector tables)
       |
       v
   data/processed/
     markdown/<active|withdrawn>/<doc_uid>.md
     json/<active|withdrawn>/<doc_uid>.json
     images/<active|withdrawn>/<circular_id>/...
     checkpoints/preprocess_checkpoint.json
     checkpoints/reports/<doc_uid>.json
       |
       v
   Stage 3: run_pipeline.py + src/pipeline/
   LOADED -> PREPROCESSED -> CHUNKED -> EMBEDDED -> STORED -> VERIFIED
       |
       v
   PostgreSQL + pgvector
     circulars, circular_chunks (1024-d vectors + HNSW index),
     circular_images, circular_tables, image_extractions,
     pipeline_stages, pipeline_stage_runs, preprocessing_checkpoints
       |
       v
   data/processed/checkpoints/reports/storage_verification_<timestamp>.md
```

### Stable document identifiers

Every document gets one identifier used everywhere:

- Active: `active_<circular_id>` (for example `active_13752`)
- Withdrawn: `withdrawn_<circular_id>` (for example `withdrawn_13065`)
- If a withdrawn record has no circular id: `withdrawn_<section_key>_<sr_no>`

This `doc_uid` appears in file names, JSON packets, checkpoints and every database table.

---

## 4. One-time project setup — step by step

Do the following **once** on the computer. Later, you only run the commands in [section 12](#12-complete-runbook--all-commands-in-order).

### 4.1 What you need before starting

| Requirement | Why it is needed | How to check |
| :--- | :--- | :--- |
| Windows 10/11 | The project was set up on Windows | — |
| **Python 3.12** | Runs all scripts | `python --version` |
| **Docker Desktop** | Runs the PostgreSQL + pgvector database in a container | Open Docker Desktop; whale icon appears in taskbar |
| About **10 GB free disk** | Python packages (~2 GB), embedding model (~2.2 GB), database and data files | Windows → Storage |
| Internet (first time only) | To install packages and download the model once | — |
| No GPU needed | Everything runs on CPU | — |

### 4.2 Step 1 — Open the project folder

Open **PowerShell** and move into the project folder:

```powershell
cd D:\rbi-circulars-chatbot
```

Everything in this document assumes you are in this folder.

### 4.3 Step 2 — Create the private Python environment (`venv`)

A virtual environment is a private toolbox of Python packages for this project only, so it cannot clash with other projects on your computer.

```powershell
python -m venv venv
```

**Check it worked:**

```powershell
Test-Path .\venv\Scripts\python.exe
```

Expected output: `True`.

> You do **not** need to activate the environment. Every command calls `.\venv\Scripts\python.exe` directly, which always uses this project's private toolbox.

### 4.4 Step 3 — Install Python packages

Two dependency lists exist:

| File | What it contains | Used for |
| :--- | :--- | :--- |
| `requirements.txt` | `requests`, `beautifulsoup4`, `python-dotenv`, `pillow`, `pymupdf`, `pdfplumber` | Raw ingestion (Stage 1) |
| `requirements-preprocess.txt` | The above **plus** `psycopg2-binary`, `google-genai`, `tiktoken`, `torch`, `sentence-transformers`, `transformers`, `numpy` | Preprocessing and storage pipeline (Stages 2 & 3) |

Install the smaller CPU-only PyTorch first, then the rest:

```powershell
.\venv\Scripts\python.exe -m pip install --upgrade pip
.\venv\Scripts\python.exe -m pip install torch --index-url https://download.pytorch.org/whl/cpu
.\venv\Scripts\python.exe -m pip install -r requirements-preprocess.txt
```

First-time installation takes about 5–15 minutes depending on internet speed.

**Check installation:**

```powershell
.\venv\Scripts\python.exe -c "import torch, sentence_transformers, transformers, psycopg2; print('torch', torch.__version__)"
```

Expected output: something like `torch 2.15.0+cpu`.

### 4.5 Step 4 — Start Docker Desktop

1. Open the Start menu, search **Docker Desktop**, and launch it.
2. Wait until the whale icon in the taskbar (bottom-right) stops animating and says "Docker Desktop is running".

**Check Docker is alive:**

```powershell
docker version
```

If you see a `Server` section, Docker is ready. If you see "error during connect", Docker Desktop is not running yet.

### 4.6 Step 5 — Create the database container (once)

The database runs inside a Docker container named **`rbi-pgvector`**, using the image **`pgvector/pgvector:pg18`** (PostgreSQL 18 with the pgvector add-on already inside). The container's internal port 5432 is exposed on your computer as **port 5433**.

```powershell
docker run -d --name rbi-pgvector `
  -e POSTGRES_USER=postgres `
  -e POSTGRES_PASSWORD=rbi_local_pass `
  -e POSTGRES_DB=rbi_circulars `
  -p 5433:5432 `
  -v rbi_pgdata:/var/lib/postgresql `
  pgvector/pgvector:pg18

docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "CREATE EXTENSION IF NOT EXISTS vector;"
```

If the container already exists, you get a name-clash error — that is fine; simply start it:

```powershell
docker start rbi-pgvector
```

**Check the container is running:**

```powershell
docker ps --filter name=rbi-pgvector
```

Expected: a row showing `rbi-pgvector ... Up ... 0.0.0.0:5433->5432/tcp`.

> You create the container only once. After a computer restart, the container stops; start it again with `docker start rbi-pgvector`. The data is stored safely in the Docker volume `rbi_pgdata`.

### 4.7 Step 6 — Create the `.env` configuration file

`.env` is a plain-text settings file at the project root. A template exists at `.env.example`. The real setup must point to the Docker database on **port 5433** (the example file shows 5432, so adjust it). Create or edit `.env`:

```ini
# --- PostgreSQL (Docker container exposed on port 5433) ---
PGHOST=localhost
PGPORT=5433
PGDATABASE=rbi_circulars
PGUSER=postgres
PGPASSWORD=rbi_local_pass

# Optional single connection string; if set, it overrides the fields above
# DATABASE_URL=postgresql://postgres:rbi_local_pass@localhost:5433/rbi_circulars

# --- Optional external vision/table model (not needed for embeddings) ---
LLM_PROVIDER=
LLM_API_KEY=
LLM_MODEL=

# --- Local, free embeddings (BGE-M3) ---
EMBED_PROVIDER=local
EMBEDDING_MODEL=BAAI/bge-m3
EMBEDDING_REVISION=5617a9f61b028005a4858fdac845db406aefb181
EMBED_DIM=1024
EMBED_DEVICE=cpu
EMBED_BATCH_SIZE=16
EMBED_NORMALIZE=1
EMBED_MAX_SEQ_LENGTH=1024

# --- Chunking ---
CHUNK_MAX_TOKENS=800
CHUNK_OVERLAP_TOKENS=140
CHUNK_MIN_TOKENS=40
TOKENIZER_NAME=BAAI/bge-m3
TOKENIZER_REVISION=5617a9f61b028005a4858fdac845db406aefb181

# --- Optional vision/image settings (only if using a paid VLM) ---
GEMINI_VLM_MODEL=gemini-2.5-flash
GEMINI_EMBED_MODEL=gemini-embedding-001
```

Optional paid keys `GEMINI_KEYS` and `API_KEYS` can be added later if you want the optional vision model for hard images. They are **never required for embeddings**.

> **Secrets warning:** Never share `.env` publicly or paste your keys into chat. Do not run `test_env.py` on a shared screen — it prints API keys in full.

### 4.8 Step 7 — Create/verify database tables

The code creates and upgrades every table automatically. Running any pipeline command triggers this. For example:

```powershell
.\venv\Scripts\python.exe run_pipeline.py --scope both --limit 1 --verify-only
```

Expected log line: `Pipeline schema verified (vector dim=1024).`

**Check the tables exist:**

```powershell
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "\dt"
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "\dv"
```

Expected: 8 tables (`circulars`, `circular_images`, `circular_tables`, `image_extractions`, `circular_chunks`, `pipeline_stages`, `pipeline_stage_runs`, `preprocessing_checkpoints`) and 2 views (`active_notifications_preprocessed`, `withdrawn_circulars_preprocessed`).

### 4.9 Step 8 — Verify pipeline configuration

Check that the project reads your settings correctly:

```powershell
.\venv\Scripts\python.exe -c "from src.pipeline.config import EMBED, CHUNK; print(EMBED.provider, EMBED.model, EMBED.dim); print(CHUNK.max_tokens, CHUNK.overlap_tokens)"
```

Expected: `local BAAI/bge-m3 1024` then `800 140`.

**Setup is complete.** Proceed to [section 12](#12-complete-runbook--all-commands-in-order) to run the project.

---

## 5. Project files and folders — what everything is for

### 5.1 Top-level files and folders

| Path | Purpose |
| :--- | :--- |
| `README.md` | Original high-level project README (ingestion-focused). |
| `SETUP_GUIDE.md` | Detailed beginner-friendly setup and storage-pipeline guide (reference). |
| `pipeline-18.md` | This document — full end-to-end guide. |
| `README_NOTIFICATIONS_INGESTION.md` | Technical details of active notification ingestion. |
| `README_PREPROCESSING.md` | Technical guide for Stage 2 preprocessing. |
| `IMPLEMENTATION_PLAN_RAW_INGESTION.md` | Architecture plan for raw ingestion. |
| `PREPROCESSING_ARCHITECTURE_AND_RESEARCH.md` | Design notes/research for preprocessing. |
| `preprocess-storage.md`, `imp-15-12.md`, `docs/DATABASE_STORAGE_GUIDE.md` | Storage pipeline explanations and schema guide. |
| `PROJECT_ISSUES_FINDINGS_LOG.md`, `issues/` | Known issues, findings and test cases discovered during development. |
| `CORPUS_STORAGE_DATA_ANALYSIS.md` | Corpus/storage analysis notes. |
| `modular_costEffective.md`, `prev_ingestion_pipeline.md` | Project requirements and previous ingestion notes. |
| `requirements.txt` | Packages for raw ingestion. |
| `requirements-preprocess.txt` | Packages for preprocessing + storage pipeline. |
| `.env` / `.env.example` | Actual settings / template. |
| `.gitignore` | Files Git should not track (data, logs, secrets, etc.). |
| `venv/` | Private Python environment. |
| `logs/` | Log files (`preprocessing.log`, `pipeline.log`). |
| `data/` | All downloaded and processed data (details below). |
| `src/` | Application code (details below). |
| `docs/` | Database documentation: `DATABASE_STORAGE_GUIDE.md` plus CSV snapshots of columns, relationships, indexes, tables and pipeline stages. |
| `experiments/` | Experimental code for circular 13730 (OCR/VLM/PDF routing prototypes). Not part of the main pipeline. |

### 5.2 Root scripts you actually run

| Script | What it does |
| :--- | :--- |
| `ingest_notifications.py` | Downloads active RBI notifications: pure HTML, official PDF, extracted text, metadata, SQLite rows, CSV/JSON exports. Resumable. |
| `extract_withdrawn_circulars.py` | Scrapes the withdrawn circulars list tables (RRA 2.0, Regulation, Supervision) into CSV/JSON and SQLite. |
| `scrape_circular_details.py` | Visits each withdrawn circular's web page and extracts PDF link, circular number, title, date, withdrawal note, full text. |
| `download_all_contents.py` | Archives pure raw HTML (and optionally PDFs) for withdrawn circulars and updates catalogues with local paths and counts. |
| `run_preprocessing.py` | Stage 2 CLI orchestrator: selects documents, runs all preprocessing modules per document, checkpoints progress, optionally loads into PostgreSQL. |
| `run_pipeline.py` | Stage 3 CLI orchestrator: selects documents, runs load → image preprocessing → chunking → embedding → storage → verification, writes a report. |
| `analyze_corpus.py` | Analysis helper for corpus statistics. |
| `check_urls.py`, `test_parser.py`, `test_parallel_fetch.py`, `test_env.py` | Development/testing helpers. `test_env.py` prints API keys in full — handle carefully. |
| `run_pipeline.py`, `run_preprocessing.py` | Main entry points (repeated here for emphasis). |

### 5.3 `src/preprocessing/` — Stage 2 code

| File | Responsibility |
| :--- | :--- |
| `config.py` | Paths, `.env` loading, `PgConfig`, `AgentConfig`, HTTP headers, directory creation. |
| `source_router.py` | Selects documents by scope/year and chooses source strategy (`HTML_PRIMARY`, `HTML_COVER_PLUS_PDF`, `METADATA_CARD`). Defines `CircularTask` and the curated 5-document sample suite. |
| `image_extractor.py` | Filters image noise, downloads genuine images into per-circular folders, records pixel size/context, detects CSS watermarks, replaces `<img>` with `[[IMAGE_REF: ...]]`. |
| `table_extractor.py` | Distinguishes real content tables from layout wrappers, unfolds merged cells into a 2D grid, creates Markdown + semantic HTML + JSON representations, replaces tables with `[[TABLE_REF: ...]]`. |
| `agent_router.py` | Optional pluggable boundary for a Vision Agent / Table Reasoning Agent; falls back to deterministic offline descriptions when no API key is configured. |
| `text_cleaner.py` | Converts cleaned HTML DOM to Markdown verbatim; extracts sorted PDF text; builds synthetic metadata cards for records without content. |
| `markdown_assembler.py` | Expands table/image anchors into full blocks, adds YAML frontmatter and withdrawn warning, writes `.md` and JSON packet atomically. |
| `checkpoint.py` | Dual-sink logger, atomic checkpoint JSON (`PREPROCESSED`/`DB_SAVED`/`FAILED`), per-document audit reports, SHA-256 helper. |
| `pg_loader.py` | Creates database/schema and performs transactional idempotent upserts into `circulars`, `circular_images`, `circular_tables`, `preprocessing_checkpoints`. |
| `schema.sql` | Pre-vector PostgreSQL schema and the two lifecycle views. |

### 5.4 `src/pipeline/` — Stage 3 code

| File | Responsibility |
| :--- | :--- |
| `config.py` | Reads all chunking/embedding/image settings into `CHUNK`, `EMBED`, `IMAGE` objects; defines paths and stage order. |
| `document_loader.py` | Discovers Stage-2 JSON packets in deterministic catalogue order and loads them as `DocumentRecord` objects. |
| `metadata.py` | Produces canonical metadata and validates required/recommended fields without inventing values. |
| `cleaning.py` | Conservative whitespace/encoding cleanup of enhanced Markdown. |
| `image_tracking.py` | Processes each image independently with fallback methods; writes statuses; wraps image blocks in `IMAGE_START`/`IMAGE_END` markers with extracted text. |
| `chunking.py` | Token counter (HF → tiktoken → heuristic), Markdown → atomic units, safe splitting of oversized tables/prose, greedy packing, token-exact overlap, chunk typing and hashes. |
| `embeddings.py` | SQLite vector cache and local BGE-M3 backend: lazy load, dimension check, revision resolution, batched inference with lock, validation, normalization. |
| `llm_client.py` | API-key-rotating client: Gemini keys first, then OpenRouter; used for optional VLM image transcription and optional remote embedding fallback. |
| `db.py` | PostgreSQL connection, schema application, safe dimension migration, vector literal formatting. |
| `repository.py` | All SQL writes/reads: image extractions, chunks, embeddings, stage state, stage-run ledger, stale-run cleanup. |
| `orchestrator.py` | Per-document stage execution, stage-run context manager, resume decisions, worker pool, error isolation, checkpoint writes. |
| `checkpoint.py` | Thread-safe JSON mirror of stage progress with monotonic updates. |
| `verification.py` | The 15 storage quality checks and Markdown report rendering. |
| `logging_utils.py` | Pipeline logger writing to `logs/pipeline.log` and stdout. |
| `schema.sql` | Post-vector PostgreSQL schema: `image_extractions`, `circular_chunks` (with vector + HNSW index), `pipeline_stages`, `pipeline_stage_runs`. |

### 5.5 `data/` — where everything is kept

| Path | Contents / purpose |
| :--- | :--- |
| `data/rbi_withdrawn_circulars.db` | SQLite catalogue DB: active notifications, withdrawn list, circular link details, raw HTML/PDF text. |
| `data/active_notifications.json` / `.csv` | Active notification catalogue (metadata + local paths + extracted text). |
| `data/all_withdrawn_circulars.json` / `.csv` | Withdrawn circular master catalogue. |
| `data/rra_2_0_withdrawn_circulars.csv`, `data/regulation_withdrawn_circulars.csv`, `data/supervision_withdrawn_circulars.csv` | Section-specific withdrawn catalogues. |
| `data/circular_link_details.csv` / `.jsonl` | Detailed withdrawn circular scraping results. |
| `data/notifications/html/` | Pure raw HTML files of active notifications. |
| `data/notifications/pdfs/` | Official binary PDFs of active notifications. |
| `data/notifications/images/` | Images folder used by ingestion. |
| `data/html/` | Pure raw HTML files for withdrawn circulars. |
| `data/pdfs/` | Downloaded PDFs for withdrawn circulars (when enabled). |
| `data/checkpoints/` | Ingestion checkpoint (`ingest_checkpoint.json`) and per-circular reports from ingestion. |
| `data/manifest/` | Notification manifest JSON. |
| `data/circular_html/`, `data/raw/`, `data/sample_circulars/` | Working/sample data folders from earlier ingestion runs. |
| `data/processed/markdown/<active|withdrawn>/<doc_uid>.md` | Stage-2 clean Markdown files (human-readable). |
| `data/processed/json/<active|withdrawn>/<doc_uid>.json` | Stage-2 self-contained JSON packets (machine contract). |
| `data/processed/images/<active|withdrawn>/<circular_id>/` | Archived extracted images. |
| `data/processed/markdown_enhanced/<active|withdrawn>/<doc_uid>.md` | Stage-3 enhanced Markdown with image traceability markers. |
| `data/processed/chunks/<active|withdrawn>/<doc_uid>.jsonl` | Chunk audit files (one JSON chunk per line). |
| `data/processed/checkpoints/preprocess_checkpoint.json` | Stage-2 resume state. |
| `data/processed/checkpoints/reports/<doc_uid>.json` | Stage-2 per-document audit reports. |
| `data/processed/checkpoints/pipeline_stages.json` | Stage-3 local stage mirror. |
| `data/processed/checkpoints/embedding_cache.sqlite` | Vector cache (SQLite). |
| `data/processed/checkpoints/reports/storage_verification_<timestamp>.md` | Stage-3 verification reports. |
| `logs/preprocessing.log` | Stage-2 log. |
| `logs/pipeline.log` | Stage-3 log. |

---

## 6. Stage 1 — Raw Ingestion and Archiving

### 6.1 Why this stage exists

Before a document can be cleaned, it must be downloaded and stored exactly as published. Keeping raw HTML and PDF files separate from later processing means:

- We do not need to hit RBI's website again when preprocessing rules change.
- HTML and PDF versions can back each other up.
- Every download can be inspected and audited.

### 6.2 Active notifications — `ingest_notifications.py`

#### What it does

1. **Discovers active circulars**
   - Latest notifications page: `NotificationUser.aspx`
   - Year archive: `BS_CircularIndexDisplay.aspx?Year=YYYY` using an ASP.NET POST request with hidden form fields (`__VIEWSTATE`, `__EVENTVALIDATION`, `__VIEWSTATEGENERATOR`, `hdnYear`, `hdnMonth`).
2. **Extracts each notification**
   - Fetches the notification web page and keeps only the circular body (`#doublescroll` or `#NotificationUser` container), removing site navigation, forms and other ASP.NET boilerplate.
   - Saves the pure HTML to `data/notifications/html/notification_<id>.html`.
   - Downloads the official binary PDF from `rbidocs.rbi.org.in` and saves it to `data/notifications/pdfs/notification_<id>.pdf`.
   - Checks the file starts with `%PDF` before saving.
3. **Handles RBI's anti-bot protection (WAF)**
   - Uses a thread-local `requests.Session` with modern browser headers.
   - First visits the circular webpage to obtain session cookies.
   - Then requests the PDF using the same cookies, a `Referer` header, and `Accept: application/pdf` header.
   - Keeps `url` (webpage) and `pdf_url` (direct PDF) strictly separate fields.
4. **Extracts text**
   - HTML text from the stored HTML.
   - PDF text using PyMuPDF.
   - Embedded reference/circular links parsed into `sub_links` JSON.
5. **Stores in SQLite**
   - Table `active_notifications` inside `data/rbi_withdrawn_circulars.db`, schema-isolated from withdrawn tables.
6. **Exports**
   - `data/active_notifications.csv`
   - `data/active_notifications.json`
   - Per-circular report/checkpoint files under `data/checkpoints/reports/`.
7. **Resumability**
   - Re-running skips circulars already marked `RAW_STORED` with an existing local PDF.

#### Why it is needed

- Preserves both HTML and PDF source formats for downstream comparison and fallback.
- Makes ingestion repeatable and resumable without hitting RBI again.
- Removes website boilerplate so later stages see only circular content.

### 6.3 Withdrawn circulars — three cooperating scripts

The withdrawn portal lists 10,800+ historical records in three sections: RRA 2.0 withdrawals, Department of Regulation withdrawals, and Department of Supervision withdrawals. They are scraped in layers.

#### `extract_withdrawn_circulars.py` — base list extractor

- Downloads the withdrawn circular portal and parses the three section containers (`div#1`, `div#2`, `div#3`).
- Extracts row fields: circular number, date, subject/title, department, section, link columns.
- Strictly separates HTML-page URLs (`url`), direct PDF URLs (`pdf_url`), `subject_url` and `circular_number_url`.
- Writes:
  - `data/all_withdrawn_circulars.csv` / `.json`
  - Section CSVs (`rra_2_0_...`, `regulation_...`, `supervision_...`)
  - SQLite table `withdrawn_circulars`

#### `scrape_circular_details.py` — deep content extractor

- Visits each linked HTML circular page.
- Extracts:
  - official PDF link and file size
  - master RBI circular number (e.g. `RBI/2024-25/51`)
  - clean title, publication date, addressed-to
  - withdrawal notice text
  - full plain-text transcript of the circular body
- Enforces polite delays and pauses on HTTP 418/429 WAF responses.
- Writes `data/circular_link_details.csv`, `data/circular_link_details.jsonl` and SQLite table `circular_link_details`.
- Command-line: optional positional `limit` and `section` (for example `scrape_circular_details.py 100 regulation`).

#### `download_all_contents.py` — raw content dual archiver

- For each withdrawn circular, stores the pure inner HTML body (boilerplate stripped) to `data/html/circular_<id>.html`.
- Optionally downloads official PDFs to `data/pdfs/` with `--save-pdf`.
- Stores both HTML text and PDF text side by side in SQLite, plus `sub_links` JSON.
- Updates the master withdrawn CSV/JSON with local content paths and flags such as `has_html` and text character counts.
- This supplies the fields later consumed by preprocessing (`html_local_path`, `pdf_local_path`, `has_html`, `html_text_chars`, `pdf_text_chars`).

### 6.4 Commands, outputs and verification (Stage 1)

Run from `D:\rbi-circulars-chatbot`:

```powershell
# Test active ingestion on 5 circulars
.\venv\Scripts\python.exe ingest_notifications.py --limit 5

# Full active ingestion for 2025–2026
.\venv\Scripts\python.exe ingest_notifications.py --years 2025,2026 --workers 2 --delay 0.3

# Withdrawn list, details and raw contents
.\venv\Scripts\python.exe extract_withdrawn_circulars.py
.\venv\Scripts\python.exe scrape_circular_details.py
.\venv\Scripts\python.exe download_all_contents.py --workers 5 --delay 0.25 --save-pdf
```

**Why these options:**

- `--limit 5` — quick smoke test before a long run.
- `--years 2025,2026` — target both years.
- `--workers` — modest parallelism that stays polite.
- `--delay` — pause between requests so RBI's firewall does not block us.
- `--save-pdf` — also keep withdrawn PDFs locally.

**Expected outputs**

- Files in `data/notifications/html/` and `data/notifications/pdfs/` (active).
- Files in `data/html/` and `data/pdfs/` (withdrawn).
- Updated `data/rbi_withdrawn_circulars.db`, `data/active_notifications.json`, `data/all_withdrawn_circulars.json`, `data/circular_link_details.csv/.jsonl`.
- Reports under `data/checkpoints/reports/`.

**How to verify**

```powershell
# Count downloaded active files
(Get-ChildItem data\notifications\html).Count
(Get-ChildItem data\notifications\pdfs).Count

# Count active and withdrawn rows in SQLite
.\venv\Scripts\python.exe -c "import sqlite3; c=sqlite3.connect('data/rbi_withdrawn_circulars.db'); print('active', c.execute('SELECT COUNT(*) FROM active_notifications').fetchone()[0]); print('withdrawn', c.execute('SELECT COUNT(*) FROM withdrawn_circulars').fetchone()[0])"

# Check PDFs look like real PDFs (first bytes should be %PDF)
.\venv\Scripts\python.exe -c "from pathlib import Path; bad=[p.name for p in Path('data/notifications/pdfs').glob('*.pdf') if p.read_bytes()[:4]!=b'%PDF']; print('bad pdfs:', bad[:5], 'count', len(bad))"
```

Expected: counts match the catalogue; `bad count 0`.

---

## 7. Stage 2 — Modular Preprocessing

### 7.1 Purpose of Stage 2

Stage 2 converts raw HTML/PDF sources into clean, structured, inspectable **Markdown** and **JSON packets**, then loads them into PostgreSQL. It is orchestrated by `run_preprocessing.py` and implemented in `src/preprocessing/`.

### 7.2 Modular design

Every responsibility lives in its own module and communicates through standard objects:

- `CircularTask` — one normalized input task (from `source_router.py`)
- `ExtractedImage` — one extracted image record (from `image_extractor.py`)
- `ExtractedTable` — one extracted table record (from `table_extractor.py`)
- `PreprocessedDocument` — the complete output packet (from `markdown_assembler.py`)

This keeps extraction rules, Markdown assembly, checkpointing and database loading independent: changing one module does not require rewriting the others.

### 7.3 Step-by-step preprocessing flow (`process_single_task`)

#### Step 1 — Task selection and source routing (`source_router.py`)

- Loads catalogues:
  - `data/active_notifications.json` → active notifications with valid HTML on disk in target years
  - `data/all_withdrawn_circulars.json` → withdrawn circulars in target years
- Builds a `CircularTask` for each row with normalized metadata (title, date, department, circular number, URLs, local HTML/PDF paths, text character counts).
- Chooses a **source strategy** per document:
  - `METADATA_CARD` — no local HTML exists. A synthetic metadata-only Markdown card is generated from title, date, department and circular number.
  - `HTML_COVER_PLUS_PDF` — HTML exists but the PDF text is substantially larger than the HTML text (`pdf_chars > max(html_chars × 1.3, html_chars + 1500)`). The HTML body is processed and the PDF text is appended as an "Enclosed Regulatory Document" section.
  - `HTML_PRIMARY` — HTML is the primary content.

**Why:** different RBI documents are stored differently on the portal; routing ensures each document is processed with the right representation instead of forcing one extraction method on all.

**Sample suite:** `--sample-suite` runs five curated documents covering a flat table circular (`active_13752`), an image-heavy circular (`active_13730`), a PDF-heavy Master Circular (`active_12815`), a withdrawn circular with merged tables/watermark (`withdrawn_13065`), and a withdrawn circular with diagram image/nested lists (`withdrawn_12816`).

#### Step 2 — Image extraction and anchoring (`image_extractor.py`)

- Scans the HTML DOM for `<img>` tags.
- Removes noise: PDF icons (`pdf.gif`, `_img_0.gif`), `APDF_` download-button icons, site icons (accessibility, print, spacer, utkarsh).
- Downloads genuine images to:
  `data/processed/images/<active|withdrawn>/<circular_id>/<doc_uid>_img_<seq>.<ext>`
- Avoids re-downloading if the local file already exists.
- Validates image content with Pillow; skips micro icons where width and height are both under 45 px.
- Captures surrounding context:
  - nearest preceding real text block (up to 280 chars)
  - nearest following real text block (up to 280 chars)
- Calls `AgentRouter.describe_image()` for a category/description (or an offline context-only description).
- Writes files atomically (`.tmp` then replace).
- Replaces the `<img>` in-place in the DOM with the anchor token `[[IMAGE_REF: <image_id>]]`.
- Separately detects CSS background watermarks via `detect_css_watermark()` and records the watermark URL (it does not treat the watermark as content).

**Why:** images are stored separately for traceability and audit, while anchors preserve the exact position of each figure inside the text.

#### Step 3 — Table extraction and anchoring (`table_extractor.py`)

- Iterates over all HTML tables.
- **Filters out layout/wrapper tables** using `_is_real_data_table()`:
  - tables containing nested tables are skipped
  - single-row `class="td"` prose wrappers are skipped
  - single-cell PDF button bars are skipped
  - requires at least 2 columns, or `tablebg` class with at least 2 rows
- **Unfolds merged cells** (`rowspan` / `colspan`) into a deterministic 2D grid matrix.
- Converts each cell to plain text, preserving links as Markdown; escapes `|`.
- Produces three representations:
  - `table_markdown` — GitHub-Flavored Markdown table
  - `table_html` — cleaned semantic HTML preserving `rowspan`/`colspan`
  - `table_json` — header/row structure
- Extra handling:
  - If the first row is a single repeated caption across all columns and the table has ≥3 rows, it is lifted out as a bold caption above the table.
  - If the table contains merged cells (`rowspan > 1` or `colspan > 1`), it calls `AgentRouter.summarize_complex_table()` for an optional natural-language summary.
  - Marks `is_complex_merged`, `extraction_method` (`DETERMINISTIC_FLAT`, `DETERMINISTIC_2D_UNFOLD`, or `AGENT_REASONED`) and `agent_status`.
- Replaces each accepted table in the DOM with `[[TABLE_REF: <table_id>]]`.

**Why:** RBI content tables often contain merged headers; unfolding them makes tables machine-readable while keeping the original semantic HTML for lossless rendering. Removing layout wrappers prevents junk pseudo-tables.

#### Step 4 — Optional LLM/agent layer (`agent_router.py`)

- Clean interface for two tasks:
  - `describe_image()` — classifies an image and optionally transcribes formulas/diagrams/flowcharts.
  - `summarize_complex_table()` — writes a concise explanation of a merged-cell table.
- If no LLM credentials are configured (`LLM_API_KEY`, `LLM_PROVIDER`), it does not fail:
  - images get `OFFLINE_CONTEXT_ONLY` descriptions based on nearby text
  - complex tables get `OFFLINE_DETERMINISTIC_UNFOLD` summaries
- If enabled with provider `openai`, it calls the OpenAI chat completions API (vision or text) and falls back to offline responses on error.

**Why:** expensive AI calls are optional and isolated behind an interface. The deterministic pipeline works fully offline and still produces useful context.

#### Step 5 — HTML/PDF to Markdown text (`text_cleaner.py`)

**HTML path — `html_dom_to_markdown_blocks()`**

- Removes `<script>`, `<style>` and the top PDF download icon row (`APDF_...`).
- If RBI's outer `table.td` wrapper exists, uses its inner content as the root.
- Walks the DOM in reading order and renders:
  - headings `h1`–`h6` → `#`, `##`, ...
  - `<hr>` → `---`
  - ordered/unordered lists → numbered/bulleted Markdown (including roman numeral ordered lists)
  - paragraphs → plain text with inline bold and links converted to Markdown links using absolute URLs
  - `<br>` → line break
  - `<p class="head">` → title heading `#` (first time when matching circular title), `##` if centered, otherwise `###`
  - paragraphs that are only an anchor token are emitted unchanged
- Normalizes Unicode (`NFKD`), collapses spaces, preserves paragraph separation.
- Legal wording, numbering and link targets are preserved verbatim.

**PDF path — `extract_clean_pdf_text()`**

- Used only for `HTML_COVER_PLUS_PDF` documents.
- Opens the PDF with PyMuPDF, reads text blocks per page, sorts them top-to-bottom then left-to-right, and strips standalone page-number footers.
- Inserts page markers `<!-- PDF_PAGE: n -->` and returns `(text, page_count)`.
- The HTML body and PDF body are combined with a separator and an "Enclosed Regulatory Document" heading.

**Metadata-card path — `build_synthetic_metadata_card()`**

- Used for `METADATA_CARD` documents without HTML.
- Produces a short Markdown card with title, status, date, department, circular number and a factual sentence stating that no HTML/PDF text was available on the portal.

**Why:** this produces readable, searchable text without rewriting regulatory language; PDF-only covering letters still contribute their full regulatory annex.

#### Step 6 — Assembly and writing (`markdown_assembler.py`)

- Replaces `[[TABLE_REF: ...]]` anchors with:
  - an HTML comment describing table id, rows, cols, merged flag
  - the Markdown table
  - an optional agent summary line
- Replaces `[[IMAGE_REF: ...]]` anchors with:
  - an HTML comment with image id, local path and pixel dimensions
  - a readable figure label and relative Markdown image link (so VS Code preview works)
  - agent/context notes
- Prepends YAML frontmatter containing document metadata (doc uid, circular id, lifecycle, year, dates, numbers, title, department, URLs, source strategy, watermark flag, counts).
- For withdrawn documents, adds a visible warning banner:
  `> [!WARNING] > REGULATORY STATUS: WITHDRAWN ...`
- Computes `content_sha256` over the final Markdown.
- Writes atomically:
  - `data/processed/markdown/<active|withdrawn>/<doc_uid>.md`
  - `data/processed/json/<active|withdrawn>/<doc_uid>.json`
- The JSON packet (`PreprocessedDocument`) is self-contained: metadata, clean Markdown, plain text stripped of links/anchors, file paths, content hash, list of image records and list of table records.

**Why:** Markdown is human-inspectable and diffable; the JSON packet is the canonical machine contract between Stage 2 and Stage 3.

#### Step 7 — Checkpoints and audit logging (`checkpoint.py`)

- Logs to `logs/preprocessing.log` and stdout.
- Maintains `data/processed/checkpoints/preprocess_checkpoint.json` with per-document state:
  - `PREPROCESSED` → Markdown/JSON exist on disk
  - `DB_SAVED` → persisted in PostgreSQL
  - `FAILED` → error recorded, batch continues
- Writes a per-document audit report to `data/processed/checkpoints/reports/<doc_uid>.json`.
- All JSON writes are atomic (`.tmp` then replace).
- Resume logic skips a document only if its status is `PREPROCESSED`/`DB_SAVED` **and** its Markdown file still exists and is non-empty.
- `--force` reprocesses everything.

**Why:** long batches survive interruptions and can be safely restarted without redoing completed work.

#### Step 8 — Optional PostgreSQL load (`pg_loader.py` + `schema.sql`)

- Creates the target database if missing (unless `DATABASE_URL` is used) and applies `src/preprocessing/schema.sql`.
- Upserts every JSON packet in a transaction (`upsert_document`):
  - `circulars` — one row per document, including full clean Markdown and counts
  - `circular_images` — child rows, deleted and re-inserted per document for idempotency
  - `circular_tables` — child rows with Markdown, semantic HTML and JSONB payload
  - `preprocessing_checkpoints` — status, content hash, duration
- Creates two convenience views: `active_notifications_preprocessed` and `withdrawn_circulars_preprocessed`.
- Marks successfully loaded documents `DB_SAVED` in the checkpoint.
- If PostgreSQL credentials are absent, preprocessing still writes Markdown/JSON and logs that loading was skipped.

**Why:** isolates parsing from persistence and guarantees repeatable, idempotent loads.

### 7.4 Commands, outputs and verification (Stage 2)

```powershell
# Curated 5-circular test suite, also loading into PostgreSQL
.\venv\Scripts\python.exe run_preprocessing.py --sample-suite --load-pg

# Process all scoped 2025–2026 circulars (active + withdrawn)
.\venv\Scripts\python.exe run_preprocessing.py --all --scope both --years 2025,2026 --load-pg

# Other useful options
.\venv\Scripts\python.exe run_preprocessing.py --limit 5 --scope both
.\venv\Scripts\python.exe run_preprocessing.py --uids active_13752,active_13730 --force
.\venv\Scripts\python.exe run_preprocessing.py --all --scope withdrawn --withdrawn-html-only
```

**Options explained**

| Option | Meaning |
| :--- | :--- |
| `--scope active` / `withdrawn` / `both` | Which lifecycle group to process (default `both`). |
| `--years 2025,2026` | Which years to include (default 2025,2026). |
| `--limit N` | Process only the first N selected documents. |
| `--all` | Process all selected documents. |
| `--uids a,b,c` | Process exactly these `doc_uid`s. |
| `--sample-suite` | Run the curated 5-document edge-case suite. |
| `--withdrawn-html-only` | Skip withdrawn records with no linked HTML. |
| `--html-only-no-pdf-enclosure` | Do not append PDF text for covering-letter circulars. |
| `--force` | Reprocess even if already checkpointed. |
| `--load-pg` | Load JSON packets into PostgreSQL after preprocessing (also happens automatically if credentials are configured). |

**Expected output**

- New/updated `.md` and `.json` under `data/processed/markdown/` and `data/processed/json/`.
- Image files under `data/processed/images/`.
- Checkpoint entries and per-document reports.
- Log lines like:
  - `[1/5] PREPROCESSED active_13752 | strategy=HTML_PRIMARY | imgs=0 | tbls=1 (merged=False) | md=... | 0.42s`
  - `=== PREPROCESSING SUMMARY === total=... | new=... | skipped=... | failed=... | pg_loaded=... | elapsed=...s`

**How to verify**

```powershell
# Recent log
Get-Content logs\preprocessing.log -Tail 20

# Count produced Markdown and JSON files
(Get-ChildItem data\processed\markdown\active -Filter *.md).Count
(Get-ChildItem data\processed\json\active -Filter *.json).Count

# Check no unresolved anchors remain inside generated Markdown (should print nothing)
Select-String -Path data\processed\markdown\*\*.md -Pattern '\[\[(IMAGE|TABLE)_REF'

# Check a JSON packet parses and inspect key fields
.\venv\Scripts\python.exe -c "import json; d=json.load(open('data/processed/json/active/active_13752.json', encoding='utf-8')); print(d['doc_uid'], d['source_strategy'], d['image_count'], d['table_count'], len(d['clean_markdown']))"

# Check checkpoint summary
.\venv\Scripts\python.exe -c "import json; s=json.load(open('data/processed/checkpoints/preprocess_checkpoint.json', encoding='utf-8'))['records']; from collections import Counter; print(Counter(v['status'] for v in s.values()))"

# Check PostgreSQL counts
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT lifecycle_status, COUNT(*) FROM circulars GROUP BY 1;"
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT COUNT(*) AS images FROM circular_images; SELECT COUNT(*) AS tables FROM circular_tables;"
```

Expected: Markdown and JSON counts match the checkpoint; no unresolved anchors; DB row counts match the number of processed documents, images and tables; failed = 0 in the summary for normal inputs.

---

## 8. Stage 3 — Chunking, Embedding and Storage

### 8.1 Purpose of Stage 3

Stage 3 consumes the Stage-2 Markdown/JSON outputs, splits the text into token-bounded **chunks**, creates local **BGE-M3 embeddings**, stores everything in PostgreSQL/pgvector with full provenance and stage history, and runs automated quality checks.

Entry point: `run_pipeline.py`  
Implementation: `src/pipeline/`

### 8.2 Modular design of Stage 3

| Module | Responsibility |
| :--- | :--- |
| `config.py` | All settings from `.env`: chunking, embeddings, images, paths, stage order |
| `document_loader.py` | Discovers Stage-2 JSON packets and loads them as `DocumentRecord` objects in deterministic catalogue order |
| `metadata.py` | Normalizes metadata and validates required/recommended fields without inventing values |
| `cleaning.py` | Conservative text cleanup: line endings, `&nbsp;`, non-breaking spaces, zero-width chars, trailing spaces, blank-line collapse |
| `image_tracking.py` | Processes each image independently with fallback methods and wraps image blocks in traceable markers |
| `chunking.py` | Builds atomic units and packs them into token-bound chunks with overlap; splits oversized tables/prose safely |
| `embeddings.py` | Loads local BGE-M3 once, validates dimension, batches/normalizes vectors, SQLite vector cache, thread-safe inference |
| `db.py` | PostgreSQL connection, schema creation, dimension migration, vector literal formatting |
| `repository.py` | All SQL reads/writes: chunks, embeddings, image extractions, stage state, stage-run ledger |
| `orchestrator.py` | Runs per-document stages, handles resume, workers, error isolation, stage ledger |
| `checkpoint.py` | Thread-safe JSON stage mirror (`pipeline_stages.json`) |
| `llm_client.py` | Key-rotating Gemini → OpenRouter client used for optional VLM image transcription; also holds legacy remote embedding code |
| `verification.py` | 15 storage checks and Markdown report rendering |
| `logging_utils.py` | Dual-sink pipeline logging |
| `schema.sql` | Post-vector tables, indexes, pgvector column, HNSW index |
| `run_pipeline.py` | CLI selection, orchestration, verification, report writing |

### 8.3 Stage order and state model

Every document moves through ordered stages:

```
PENDING -> LOADED -> PREPROCESSED -> CHUNKED -> EMBEDDED -> STORED -> VERIFIED
```

State is recorded in three places:

1. **`pipeline_stages`** — latest stage per document with counters; monotonic (never moves backwards).
2. **`pipeline_stage_runs`** — one ledger row per stage attempt with status (`RUNNING`, `SUCCESS`, `FAILED`, `SKIPPED`, `ABANDONED`), timing, input/output references, record counts, error message and JSON details.
3. **`data/processed/checkpoints/pipeline_stages.json`** — local JSON mirror used for fast progress display; monotonic updates.

At startup, `Orchestrator` calls `close_stale_stage_runs()`: any `RUNNING` row left by an interrupted process is marked `ABANDONED` with a duration and reason, so the ledger never stays falsely "running".

Actual resume decisions are **artifact-based** (files and DB counts), not just stage labels.

### 8.4 Document selection and loading (`document_loader.py`, `metadata.py`)

- `discover(scope, limit, circular_ids, all_docs)`:
  - Builds an ordered list of `doc_uid`s from the catalogues in the same order preprocessing used.
  - Active order: rows from `active_notifications.json` with year 2025/2026 and `has_html`.
  - Withdrawn order: rows from `all_withdrawn_circulars.json` with 2025/2026 dates and `has_html`.
  - Keeps only documents whose Stage-2 JSON packet exists and whose Markdown path is a real file.
  - Applies `circular_ids` filtering, optional explicit doc uids, `--all`, or `--limit`.
- Each loaded JSON becomes a `DocumentRecord` carrying metadata, clean Markdown, image list and table list.

### 8.5 LOADED stage

For each document:

1. `_ensure_document_row()` checks whether the `circulars` row exists; if missing, it loads it from the JSON packet via `src.preprocessing.pg_loader.upsert_document()`. This happens before the stage ledger row is created because the ledger has a foreign key to `circulars`.
2. `validate_metadata()` reports missing required fields (`doc_uid`, `title`, `lifecycle_status`, `year`), missing recommended fields, or empty Markdown. Nothing is fabricated; issues are logged.
3. `build_metadata()` produces a canonical flattened metadata dict.
4. A `LOADED` stage-run row is written with the JSON path as input reference and `circulars` as output reference.

### 8.6 PREPROCESSED stage — image extraction and document enhancement

**Input:** Stage-2 clean Markdown, images list and tables list from the JSON packet.

1. **Image tracking (`image_tracking.py`)**
   - Each image in the document is processed independently and assigned a sequential `image_number` equal to its start/end boundary number.
   - Configurable method order (`IMAGE_METHODS`, default `rapid_latex_ocr,vlm_gemini,context_only`):
     - `rapid_latex_ocr` — local LaTeX OCR if installed; checks non-empty and balanced braces.
     - `vlm_gemini` — optional vision LLM transcription via `LLMClient` (Gemini keys rotated first, then OpenRouter). Guarded by a per-document budget (`IMAGE_MAX_VLM`, default 60).
     - `context_only` — falls back to the Stage-2 context description; marked `OFFLINE_ONLY` because it is not a faithful transcription.
   - Every attempt is recorded in `methods_attempted`.
   - Final statuses: `OK`, `OFFLINE_ONLY`, or `FAILED` with a reason (missing file, all methods failed).
   - Enhanced Markdown wraps every image block with traceability markers:

     ```html
     <!-- IMAGE_START image_number="3" image_id="..." start="3" end="3" status="OK" -->
     ...original image block lines...
     > *Extracted content (method):*
     > ...transcribed text...
     <!-- IMAGE_END image_number="3" image_id="..." -->
     ```

     Failed/offline images get a short note inside the markers instead of invented text.
   - Image blocks are identified by the Stage-2 marker line `<!-- IMAGE: <image_id> | ... -->`.

2. **Cleaning (`cleaning.py`)**
   - The enhanced Markdown is passed through `clean_text()`: normalizes line endings, replaces `&nbsp;`/`\xa0`, removes zero-width characters, strips trailing spaces per line, collapses 3+ newlines to a blank line, ensures a trailing newline. Wording is never changed.

3. **Persistence**
   - Written atomically to `data/processed/markdown_enhanced/<active|withdrawn>/<doc_uid>.md`.
   - Image extraction records are written to PostgreSQL table `image_extractions` via `replace_image_extractions()` (delete then insert for idempotency).
   - Stage details record `images_ok` and `images_failed`.
   - `pipeline_stages` is updated with image counters.

4. **Resume behavior**
   - If the enhanced Markdown file exists and is non-empty and `--force` is not set, the whole stage is skipped and a `SKIPPED` ledger row is recorded.

### 8.7 CHUNKED stage — token-based chunking (`chunking.py`)

**Input:** enhanced Markdown.

**Tokenizer (`TokenCounter`)**

Preference order:

1. HuggingFace tokenizer `BAAI/bge-m3` at pinned revision (`TOKENIZER_NAME`, `TOKENIZER_REVISION`) — exact model token counts.
2. `tiktoken` (`cl100k_base`) as a proxy if the HF tokenizer cannot load.
3. Word/character heuristic (`max(words, ceil(chars/4))`) as a last resort.

The same tokenizer is used for counting and for extracting overlap tails, so overlap is token-exact.

**Sub-step A — Markdown to atomic units (`_to_units`)**

Walks lines and produces typed units:

- `heading` — `#`..`######` lines; updates current section heading
- `prose` — contiguous non-blank lines separated by blank lines
- `table` — contiguous lines starting with `|`
- `formula` — `$$ ... $$` blocks (single-line or multi-line)
- `image` — blocks from `<!-- IMAGE_START` through the matching `<!-- IMAGE_END` line; image numbers are extracted from the start marker

**Sub-step B — Oversized-table splitting (`_split_oversized_tables`, `_split_table`)**

- Only tables whose token count exceeds `CHUNK_MAX_TOKENS` are split.
- A standard Markdown table is split by **data rows**; every resulting part repeats the header and separator row, so each part remains a valid table.
- Each part becomes a separate `table` unit with section heading suffixed `(table part i/n)`.
- Non-standard tables (missing separator row, fewer than 3 lines) are left intact.
- Formulas and image blocks are never split here.

**Sub-step C — Oversized prose splitting (`_split_oversized_units`, `_split_prose`)**

- Prose units larger than the token budget are split:
  - first by line
  - long single lines are split at sentence boundaries (`! ? ; : .`)
  - pieces are packed up to the token budget
- Each part keeps the original heading with suffix `(part i/n)`.

**Sub-step D — Final hard cap (`_enforce_token_cap`, `_hard_split_unit`, `_split_long_line`)**

- Any remaining non-formula/non-image unit still above the budget is split by line/sentence, then by words as a last resort.
- Guarantees no non-atomic unit exceeds `CHUNK_MAX_TOKENS`.

**Sub-step E — Greedy packing into chunks (`chunk`)**

- Units are appended while the cumulative token count stays within `CHUNK_MAX_TOKENS` (default 800).
- Headings set the pending section heading but are also included in the current chunk flow; `section_heading` for a chunk is the last unit heading seen, or pending heading, or `Preamble`.
- When adding a unit would overflow, the current chunk is flushed and a new chunk starts with **overlap** taken from the tail of the previous chunk's prose only:
  - tail length = `CHUNK_OVERLAP_TOKENS` (default 140 tokens)
  - produced with `tokenizer.decode(tokenizer.encode(previous_prose)[-140:])`
  - prepended to the new chunk text with a blank line
- Oversized atomic units (`table`, `formula`, `image` above budget) become their own chunk.
- Chunk type is derived from unit kinds:
  - only tables → `table`
  - only formulas → `formula`
  - only prose (plus headings) → `prose`
  - a single non-table/non-formula kind → `prose`
  - mixed kinds → `mixed`
- Tiny trailing prose chunks below `CHUNK_MIN_TOKENS` (default 40) are discarded when previous chunks exist, but the first chunk and non-prose chunks are kept. Remaining chunks are renumbered `1..N` contiguously.

**Each chunk stores**

- `chunk_index` (1..N)
- `section_heading`
- `chunk_type`
- `token_count` and `char_count` measured on the final chunk text (including overlap)
- `chunk_text`
- `image_numbers` referenced by image blocks inside the chunk
- `content_sha256` over `chunk_text`

**Sub-step F — Persistence**

- Chunk rows are built by `chunk_to_row()`:

```json
{
  "chunk_id": "<doc_uid>_chunk_0001",
  "doc_uid": "...",
  "circular_id": "...",
  "lifecycle_status": "...",
  "year": 2026,
  "chunk_index": 1,
  "section_heading": "...",
  "chunk_type": "prose",
  "token_count": 812,
  "char_count": 3120,
  "chunk_text": "...",
  "metadata": "{...}",
  "image_numbers": "[1, 3]",
  "content_sha256": "..."
}
```

- Written to:
  - `data/processed/chunks/<active|withdrawn>/<doc_uid>.jsonl` (one JSON row per line)
  - PostgreSQL table `circular_chunks` via `replace_chunks()` (delete document rows, insert all new rows in one transaction)
- Stage details record tokenizer backend, max tokens and overlap tokens.

**Resume behavior**

- If the chunk JSONL file exists and is non-empty and `--rechunk`/`--force` is not set, chunking is skipped and chunk rows are read back from the DB for embedding.

### 8.8 EMBEDDED stage — local BGE-M3 embeddings (`embeddings.py`)

**Model configuration (`.env`)**

| Variable | Default / current value | Purpose |
| :--- | :--- | :--- |
| `EMBED_PROVIDER` | `local` | Selects the local sentence-transformers backend. |
| `EMBEDDING_MODEL` | `BAAI/bge-m3` | 1024-d, 8192-token context, multilingual, MIT, free. |
| `EMBEDDING_REVISION` | pinned commit hash | Reproducible model version. |
| `EMBED_DIM` | `1024` | Must match model output. |
| `EMBED_DEVICE` | `cpu` | Inference device. |
| `EMBED_BATCH_SIZE` | `16` | Texts per forward pass. |
| `EMBED_NORMALIZE` | `1` | L2-normalize vectors. |
| `EMBED_MAX_SEQ_LENGTH` | `1024` | Sentence-transformers max sequence length. |
| `EMBED_CACHE_PATH` | `data/processed/checkpoints/embedding_cache.sqlite` | Vector cache file. |

**Loading (`LocalBackend`)**

- Model loaded lazily, once per process, guarded by a lock (double-checked).
- `SentenceTransformer(model, device=..., revision=..., trust_remote_code=False)`.
- Sets `max_seq_length = min(EMBED_MAX_SEQ_LENGTH, model.max_seq_length)`.
- Reads the model's real output dimension (`get_embedding_dimension`/`get_sentence_embedding_dimension`) and raises if it differs from `EMBED_DIM`; this prevents mixing incompatible vectors.
- Resolves the concrete commit hash from the model config (`_commit_hash`) and stores it as the revision; falls back to configured revision or `unresolved`.
- Inference is guarded by an inference lock so multiple worker threads share one model and never run overlapping forward passes.

**Vector cache (`EmbeddingCache`)**

- SQLite table `embeddings` with columns `key (PK), model, revision, dim, content_sha256, vector (float32 BLOB), created_at`.
- Cache key format: `<model>|rev=<revision>|dim=<dim>|<content_sha256>`.
- Cache hits skip the model entirely.
- Reads/writes are protected by a thread lock and committed immediately.
- Stored vectors are validated for dimension on read; malformed-size rows are treated as cache misses.

**Embedding flow (`Embedder.embed`)**

1. If embeddings are disabled (remote provider without keys), return empty vectors plus per-chunk errors.
2. Ensure backend/model is loaded.
3. For every chunk:
   - look up cache by key
   - use a hit if vector length equals `EMBED_DIM`
   - otherwise add to pending list
4. Deduplicate pending chunks by `content_sha256` so identical text is encoded once.
5. Encode pending texts in batches of `EMBED_BATCH_SIZE`:
   - local backend: `model.encode(texts, batch_size, normalize_embeddings=EMBED_NORMALIZE, convert_to_numpy=True, show_progress_bar=False)`
   - remote backend (`_encode_remote`, optional opt-in): sets `llm.embed_model`/`embed_dim` and calls Gemini/OpenRouter via `LLMClient.embed_texts`
6. Validate each vector: correct length and all finite values. Valid vectors are stored in the result map and written to cache.
7. On a batch failure, retry one chunk at a time; record per-chunk errors on failure.
8. Return `(sha -> vector, sha -> error, metadata)` where metadata holds `embedding_model`, `embedding_dim`, `embedding_revision`.

**Writing vectors (`repository.set_embeddings`)**

For each chunk id with a vector, updates `circular_chunks`:

- `embedding = <vector literal>::vector`
- `embedding_model`, `embedding_dim`, `embedding_revision`
- `embedded_at = NOW()`

The vector literal is formatted to 7 significant digits by `db.vector_literal()`.

**Resume behavior**

- Embedding is skipped only when not forced and the DB already holds at least as many non-null embeddings for the document as chunks in the document. This survives runs interrupted between chunking and embedding.

### 8.9 STORED stage

- Confirms chunks and embeddings are persisted for the document.
- Writes a `STORED` stage-run row with input reference = chunk JSONL path, output reference = `circular_chunks`, record count = number of chunks.
- Updates `pipeline_stages.stage = STORED`.

### 8.10 VERIFIED stage and verification checks (`verification.py`)

`verification.verify(conn, doc_uids)` runs 15 checks against the selected documents:

| # | Check | What it proves |
| :--- | :--- | :--- |
| 1 | `documents_present` | every selected document exists in `circulars` |
| 2 | `no_orphan_chunks` | no chunk references a missing document |
| 3 | `no_empty_chunks` | no chunk has blank text after trimming |
| 4 | `unique_chunk_indices` | no duplicate `(doc_uid, chunk_index)` |
| 5 | `contiguous_chunk_indices` | each document's indices start at 1, end at count, no gaps |
| 6 | `chunk_metadata_present` | every chunk has lifecycle status and section heading |
| 7 | `embeddings_present` | every chunk has a non-null embedding |
| 8 | `embedding_dim_consistent` | every vector has configured dimension (1024) |
| 9 | `embedding_model_consistent` | every vector's model column equals configured model |
| 10 | `embedding_provenance_dim` | every vector's `embedding_dim` column matches config |
| 11 | `embedding_revision_recorded` | every vector has a non-null, non-`unresolved` revision |
| 12 | `embeddings_normalized` | every vector norm is within 0.01 of 1 (skipped safely if `vector_norm()` unavailable) |
| 13 | `image_boundaries_present` | every `image_extractions` row has start and end boundary numbers |
| 14 | `stage_counts_match` | `pipeline_stages.chunk_count` and `embedding_count` match actual rows |
| 15 | `retrievable_by_circular_id` | chunks join to `circulars` and match `circular_id` (count > 0) |

Also captured in the report:

- `failed_images` — count of `image_extractions` rows with status `FAILED`
- `total_chunks` — chunks for the selected docs
- `embedded_chunks` — chunks with embeddings

`run_pipeline.py` then:

- marks documents `VERIFIED` in `pipeline_stages` (in `--verify-only` mode every selected document is marked; in a processing run only documents whose processing result was `OK` are marked)
- logs a snapshot of `pipeline_stage_runs` grouped by status with averages
- writes the Markdown report to `data/processed/checkpoints/reports/storage_verification_<YYYYMMDD_HHMMSS>.md`
- returns exit code `0` if all checks pass, `1` otherwise

### 8.11 Orchestration, parallelism and error isolation (`orchestrator.py`)

- `process_document(doc)` runs the complete sequence for one document with its own PostgreSQL connection.
- `run(docs, workers)`:
  - `workers > 1` uses a `ThreadPoolExecutor` over documents (default `--workers 1`)
  - each worker opens its own connection (no shared cursors)
  - the embedding model is shared and serialized by its inference lock
  - file I/O, cleaning, chunking, JSON and SQL run concurrently across workers
- Per-document errors are caught and recorded in `summary["results"]` with status `FAILED`; one bad circular never stops the batch.
- An exception inside a stage marks its stage-run row `FAILED` with the error message before re-raising.
- `Orchestrator.close()` closes the embedding cache connection.
- CLI flags:
  - `--force`: re-run all stages
  - `--rechunk`: force re-chunk and re-embed (keeps enhanced Markdown)
  - `--reembed`: force re-embed only (keeps chunks)
  - `--verify-only`: skip processing, run verification only
  - `--workers N`: parallel document workers
  - `--scope active|withdrawn|both`
  - `--limit N`, `--all`, `--circular-ids a,b,c`

### 8.12 Stage 3 commands, outputs and verification

```powershell
# Ensure the database container is running
docker start rbi-pgvector
docker ps --filter name=rbi-pgvector

# Validation batch: 10 circulars from active scope
.\venv\Scripts\python.exe run_pipeline.py --scope active --limit 10 --rechunk --workers 4

# Whole scoped corpus (active + withdrawn, all discoverable)
.\venv\Scripts\python.exe run_pipeline.py --scope both --all --workers 4

# Verification only (seconds, no processing)
.\venv\Scripts\python.exe run_pipeline.py --scope both --all --verify-only

# Re-embed while keeping chunks
.\venv\Scripts\python.exe run_pipeline.py --scope both --limit 10 --reembed --workers 4

# Specific circulars by RBI id or doc_uid
.\venv\Scripts\python.exe run_pipeline.py --circular-ids 13744,13743 --rechunk
.\venv\Scripts\python.exe run_pipeline.py --circular-ids active_13752,withdrawn_13065 --rechunk
```

**Why the flags matter**

| Flag | Meaning |
| :--- | :--- |
| `--scope active|withdrawn|both` | Selects lifecycle group. Default is `active`; use `both` for the full 688-document corpus. |
| `--limit N` | First N documents in deterministic catalogue order. |
| `--all` | All discoverable documents in scope. |
| `--workers N` | Up to N documents processed concurrently. Each worker has its own DB connection; model inference is serialized. |
| `--rechunk` | Recreate chunks and re-embed; keeps existing enhanced Markdown/images unless `--force`. |
| `--reembed` | Regenerate embeddings only; keeps chunks. |
| `--verify-only` | Skip processing, only run verification and write report. |
| `--circular-ids` | Select explicit circular ids or doc_uids. |
| `--force` | Redo all stages including image preprocessing. |

**Expected outputs**

- `data/processed/markdown_enhanced/<active|withdrawn>/<doc_uid>.md`
- `data/processed/chunks/<active|withdrawn>/<doc_uid>.jsonl`
- Vectors in PostgreSQL `circular_chunks`
- `data/processed/checkpoints/embedding_cache.sqlite`
- `data/processed/checkpoints/pipeline_stages.json`
- `data/processed/checkpoints/reports/storage_verification_<timestamp>.md`
- `logs/pipeline.log`

**Expected log lines**

- On startup: `Pipeline schema verified (vector dim=1024).`
- During a run: `[active_13752] DONE chunks=... in ...s`
- At the end:
  - `=== PIPELINE SUMMARY === total=... ok=... failed=... chunks=... embedded=... failed_images=...`
  - `Verification report: D:\rbi-circulars-chatbot\data\processed\checkpoints\reports\storage_verification_<timestamp>.md`
  - `Overall verification: PASS`

**How to verify**

```powershell
# Latest report
Get-ChildItem data\processed\checkpoints\reports\storage_verification_*.md |
  Sort-Object LastWriteTime -Descending | Select-Object -First 1 | Get-Content

# Recent pipeline log
Get-Content logs\pipeline.log -Tail 30

# Database totals
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT COUNT(*) AS chunks, COUNT(embedding) AS embedded FROM circular_chunks;"
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT embedding_model, embedding_dim, COUNT(*) FROM circular_chunks GROUP BY 1,2;"
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT stage, COUNT(*) FROM pipeline_stages GROUP BY 1 ORDER BY 1;"
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT stage, status, COUNT(*), ROUND(AVG(duration_ms)) AS avg_ms FROM pipeline_stage_runs GROUP BY 1,2 ORDER BY 1,2;"
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT MIN(token_count) AS min_tok, ROUND(AVG(token_count))::int AS avg_tok, MAX(token_count) AS max_tok FROM circular_chunks;"
```

Expected: every chunk has an embedding; model `BAAI/bge-m3` and dimension `1024` for all rows; max tokens under the model window (1024); report shows PASS for all 15 checks.

---

## 9. Reliability: checkpoints, resume, logging and parallelism

### 9.1 Checkpoints across the three stages

| Stage | Checkpoint file | Database state | When work is skipped |
| :--- | :--- | :--- | :--- |
| Stage 1 — active ingestion | SQLite row status + local files; `data/checkpoints/` reports | `active_notifications` table | Already `RAW_STORED` with local PDF present |
| Stage 1 — withdrawn | Local files + catalogue JSON/CSV + SQLite | SQLite tables | Existing local records / flags |
| Stage 2 — preprocessing | `data/processed/checkpoints/preprocess_checkpoint.json` + per-doc reports | `preprocessing_checkpoints` table | Status `PREPROCESSED`/`DB_SAVED` and Markdown file exists/non-empty |
| Stage 3 — storage pipeline | `data/processed/checkpoints/pipeline_stages.json` | `pipeline_stages`, `pipeline_stage_runs`, `circular_chunks`, `circular_images`/`image_extractions` | Artifact-based checks (enhanced Markdown exists; chunk JSONL exists; DB embeddings >= chunks) |

### 9.2 Resume details in Stage 3

- **PREPROCESSED resume:** enhanced Markdown exists and is non-empty → skip image tracking; record `SKIPPED`.
- **CHUNKED resume:** chunk JSONL exists and is non-empty → skip chunking; load chunk rows from DB for embedding.
- **EMBEDDED resume:** DB already holds at least as many embeddings as chunks → skip embedding; record `SKIPPED`.
- **Stage labels are monotonic:** a re-run of an earlier stage never moves a document backwards in `pipeline_stages`/`pipeline_stages.json`.
- **Stale-run cleanup:** leftover `RUNNING` rows become `ABANDONED` at the next start.
- **Per-document error isolation:** one failing document does not stop others; failures are recorded with messages.
- **Idempotent writes:** chunks and images are replaced per document, not appended.
- **Dimension guard/migration:** changing `EMBED_DIM` triggers a safe migration that clears stale vectors and rebuilds the HNSW index; documents are moved back to `CHUNKED` so they will be re-embedded.
- **Freshness guard:** embeddings count is compared with chunk count before treating embeddings as done.

### 9.3 Logging

- Stage 2: `logs/preprocessing.log` and stdout; one line per document plus final summary.
- Stage 3: `logs/pipeline.log` and stdout; per-document lines, stage-run summary, final PIPELINE SUMMARY and verification result.
- Secrets are never logged by pipeline code. Avoid running `test_env.py` in shared settings because it prints keys.

### 9.4 Parallelism and performance (measured)

- `--workers N` processes multiple documents concurrently; each worker has its own PostgreSQL connection.
- The embedding model is shared and inference is serialized by a lock, so workers do not duplicate the ~2.2 GB model in memory.
- Embedding dominates CPU time (roughly 99% of compute); loading, cleaning, chunking and SQL are fast.
- Typical timings on the CPU setup: first run downloads BGE-M3 (~2.2 GB); a 10-document embedding batch takes about 10 minutes; a large 257-chunk master circular took about 24 minutes; a re-run over unchanged documents does no inference and verification finishes in seconds.

---

## 10. Database schema and data model

### 10.1 Two database layers

| Layer | Where | Why |
| :--- | :--- | :--- |
| **SQLite catalogue** | `data/rbi_withdrawn_circulars.db` | Raw ingestion metadata, catalogues, raw HTML/PDF text. |
| **PostgreSQL + pgvector** | Docker container `rbi-pgvector`, database `rbi_circulars` | Main queryable knowledge base with chunks, vectors, images, tables, stage history. |

### 10.2 PostgreSQL tables

| Table | Purpose |
| :--- | :--- |
| `circulars` | One row per circular/document. Holds metadata, full clean Markdown, plain text, local paths, counts, content hash. Primary key `doc_uid`. |
| `circular_images` | One row per image discovered in preprocessing: path, dimensions, context, anchor, agent description. Key `image_id`, FK `doc_uid`. |
| `circular_tables` | One row per table: counts, merged flag, extraction method, anchor, Markdown, semantic HTML, structured JSONB. Key `table_id`, FK `doc_uid`. |
| `image_extractions` | Stage-3 per-image processing: boundary numbers, source, path, methods attempted, method used, status, failure reason, extracted text. Key `extraction_id`, FK `doc_uid`. |
| `circular_chunks` | Searchable pieces: text, metadata, `embedding vector(1024)`, provenance, keyword `tsv`, hash. Key `chunk_id`, FK `doc_uid`. |
| `pipeline_stages` | Latest stage per document with counters (`chunk_count`, `embedding_count`, `images_ok`, `images_failed`, `error_message`, `updated_at`). Key `doc_uid`. |
| `pipeline_stage_runs` | Every stage attempt: stage, status, start/finish time, duration, input/output refs, records in/out, error message, JSON details. Key `run_id`. |
| `preprocessing_checkpoints` | Stage-2 resume state: status, content hash, duration, error. Key `doc_uid`. |

**Views**

- `active_notifications_preprocessed` — rows of `circulars` with `lifecycle_status = 'ACTIVE'`.
- `withdrawn_circulars_preprocessed` — rows with `lifecycle_status = 'WITHDRAWN'`.

### 10.3 `circular_chunks` details

Key columns:

- Identity and metadata: `chunk_id` (PK), `doc_uid` (FK → `circulars`, `ON DELETE CASCADE`), `circular_id`, `lifecycle_status`, `year`, `chunk_index`, `section_heading`, `chunk_type`, `token_count`, `char_count`, `metadata` (JSONB), `image_numbers` (JSONB), `content_sha256`, `created_at`
- Text and keyword search: `chunk_text`, generated `tsv` via `to_tsvector('english', chunk_text)`, GIN index `idx_chunks_tsv`
- Vectors: `embedding vector(1024)`, HNSW index `idx_chunks_embedding_hnsw` using `vector_cosine_ops`
- Provenance: `embedding_model`, `embedding_dim`, `embedding_revision`, `embedded_at`
- Constraints: unique `(doc_uid, chunk_index)`

### 10.4 Relationships

```
circulars (doc_uid) 1 ─── N circular_chunks      (ON DELETE CASCADE)
circulars (doc_uid) 1 ─── N circular_images
circulars (doc_uid) 1 ─── N circular_tables
circulars (doc_uid) 1 ─── N image_extractions
circulars (doc_uid) 1 ─── 1 pipeline_stages
circulars (doc_uid) 1 ─── N pipeline_stage_runs
```

### 10.5 Schema management and migrations (`db.py`)

- `ensure_schema()` applies `src/preprocessing/schema.sql` then `src/pipeline/schema.sql`, substituting `EMBED_DIM` into the `vector({EMBED_DIM})` column.
- `_migrate()` is idempotent:
  - adds missing provenance columns (`embedding_model`, `embedding_dim`, `embedding_revision`, `embedded_at`) and the model index
  - inspects the declared `circular_chunks.embedding` type; if its dimension differs from `EMBED_DIM`, it drops the HNSW index, converts the column to the new dimension with `USING NULL`, clears provenance columns, rebuilds the HNSW index, resets `pipeline_stages.embedding_count` and moves `EMBEDDED`/`STORED`/`VERIFIED` docs back to `CHUNKED` so they will be re-embedded.
- This guarantees vectors from different dimensions or models are never mixed.

---

## 11. Configuration reference (.env settings)

### 11.1 Database (Stage 2 and Stage 3)

| Variable | Example | Meaning |
| :--- | :--- | :--- |
| `PGHOST` | `localhost` | Database host. |
| `PGPORT` | `5433` | Port mapped to Docker container's 5432. |
| `PGDATABASE` | `rbi_circulars` | Database name. |
| `PGUSER` | `postgres` | Database user. |
| `PGPASSWORD` | `rbi_local_pass` | Database password (match what Docker was started with). |
| `DATABASE_URL` | optional | Single connection URI; overrides individual PG fields if set. |

### 11.2 Optional LLM/Vision (Stage 2 agent and Stage 3 image VLM)

| Variable | Meaning |
| :--- | :--- |
| `LLM_PROVIDER` | Provider name for Stage-2 agent; blank = offline deterministic mode; `openai` = OpenAI chat completions. |
| `LLM_API_KEY` | API key for Stage-2 agent. |
| `LLM_MODEL` | Model name for Stage-2 agent (default `gpt-4o-mini` in code). |
| `IMAGE_METHODS` | Ordered per-image methods for Stage 3 (default `rapid_latex_ocr,vlm_gemini,context_only`). |
| `IMAGE_MAX_VLM` | Per-document cap on VLM image attempts (default `60`). |
| `GEMINI_KEYS` | Comma-separated Gemini API keys for optional VLM. |
| `API_KEYS` | Comma-separated OpenRouter API keys for optional VLM/fallback. |
| `GEMINI_VLM_MODEL` | Gemini vision model (default `gemini-2.5-flash`). |
| `GEMINI_EMBED_MODEL` | Legacy Gemini embedding model name (only used if remote embedding path is explicitly chosen). |

### 11.3 Embeddings (Stage 3)

| Variable | Default | Meaning |
| :--- | :--- | :--- |
| `EMBED_PROVIDER` | `local` | Use local model; never an API by default. |
| `EMBEDDING_MODEL` | `BAAI/bge-m3` | Embedding model id. |
| `EMBEDDING_REVISION` | pinned hash | Pinned model commit for reproducibility. |
| `EMBED_DIM` | `1024` | Expected vector size; validated at load. |
| `EMBED_DEVICE` | `cpu` | `cpu` or `cuda` if available. |
| `EMBED_BATCH_SIZE` | `16` | Texts per forward pass. |
| `EMBED_NORMALIZE` | `1` | L2-normalise vectors. |
| `EMBED_MAX_SEQ_LENGTH` | `1024` | Max tokens the model encodes per text. |
| `EMBED_CACHE_PATH` | `data/processed/checkpoints/embedding_cache.sqlite` | SQLite vector cache location. |

### 11.4 Chunking (Stage 3)

| Variable | Default | Meaning |
| :--- | :--- | :--- |
| `CHUNK_MAX_TOKENS` | `800` | Target maximum chunk body size. |
| `CHUNK_OVERLAP_TOKENS` | `140` | Token overlap between consecutive chunks (~17.5%). |
| `CHUNK_MIN_TOKENS` | `40` | Minimum size for trailing prose chunks before discarding. |
| `TOKENIZER_NAME` | `BAAI/bge-m3` | Tokenizer used for exact token counts. |
| `TOKENIZER_REVISION` | pinned hash | Tokenizer revision matching the model. |

---

## 12. Complete runbook — all commands in order

Run everything from `D:\rbi-circulars-chatbot` in PowerShell.

### 12.1 Daily/start check

```powershell
docker start rbi-pgvector
docker ps --filter name=rbi-pgvector
```

**Why:** the PostgreSQL container stops after a computer restart; data remains safe in its volume.

### 12.2 (Optional) Refresh raw content — Stage 1

Only needed if you want fresh RBI circulars; the corpus is already downloaded.

```powershell
# Quick active test
.\venv\Scripts\python.exe ingest_notifications.py --limit 5

# Full active ingestion for 2025–2026
.\venv\Scripts\python.exe ingest_notifications.py --years 2025,2026 --workers 2 --delay 0.3

# Withdrawn circulars (long-running; polite delays built in)
.\venv\Scripts\python.exe extract_withdrawn_circulars.py
.\venv\Scripts\python.exe scrape_circular_details.py
.\venv\Scripts\python.exe download_all_contents.py --workers 5 --delay 0.25 --save-pdf
```

### 12.3 Preprocess — Stage 2

```powershell
# Recommended first: curated tricky-case suite
.\venv\Scripts\python.exe run_preprocessing.py --sample-suite --load-pg

# All 2025–2026 active + withdrawn circulars
.\venv\Scripts\python.exe run_preprocessing.py --all --scope both --years 2025,2026 --load-pg
```

### 12.4 Storage pipeline — Stage 3

```powershell
# Validate on 10 documents first (first run downloads BGE-M3 ~2.2 GB once)
.\venv\Scripts\python.exe run_pipeline.py --scope active --limit 10 --rechunk --workers 4

# Process everything in both scopes
.\venv\Scripts\python.exe run_pipeline.py --scope both --all --workers 4

# Re-verify anytime (no processing, seconds)
.\venv\Scripts\python.exe run_pipeline.py --scope both --all --verify-only

# Other useful commands
.\venv\Scripts\python.exe run_pipeline.py --scope both --limit 10 --reembed --workers 4
.\venv\Scripts\python.exe run_pipeline.py --circular-ids 13744,13743 --rechunk
.\venv\Scripts\python.exe run_pipeline.py --scope both --all --force --workers 4
```

### 12.5 Inspect results

```powershell
# Latest verification report
Get-ChildItem data\processed\checkpoints\reports\storage_verification_*.md |
  Sort-Object LastWriteTime -Descending | Select-Object -First 1 | Get-Content

# Recent pipeline log
Get-Content logs\pipeline.log -Tail 30

# Recent preprocessing log
Get-Content logs\preprocessing.log -Tail 30

# Database counts
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT lifecycle_status, COUNT(*) FROM circulars GROUP BY 1;"
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT stage, COUNT(*) FROM pipeline_stages GROUP BY 1 ORDER BY 1;"
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT stage, status, COUNT(*), ROUND(AVG(duration_ms)) AS avg_ms FROM pipeline_stage_runs GROUP BY 1,2 ORDER BY 1,2;"
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT embedding_model, embedding_dim, COUNT(*) FROM circular_chunks GROUP BY 1,2;"
```

---

## 13. How to verify and cross-check every stage

### 13.1 Setup checklist

| Check | Command | Expected |
| :--- | :--- | :--- |
| Python environment exists | `Test-Path .\venv\Scripts\python.exe` | `True` |
| Packages import | `.\venv\Scripts\python.exe -c "import torch, sentence_transformers, transformers, psycopg2; print('ok')"` | `ok` |
| Docker running | `docker version` | Includes `Server:` section |
| DB container up | `docker ps --filter name=rbi-pgvector` | Row shows `Up ... 0.0.0.0:5433->5432/tcp` |
| Schema exists | `docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "\dt"` | 8 tables |
| Config loaded | `.\venv\Scripts\python.exe -c "from src.pipeline.config import EMBED, CHUNK; print(EMBED.provider, EMBED.model, EMBED.dim, CHUNK.max_tokens, CHUNK.overlap_tokens)"` | `local BAAI/bge-m3 1024 800 140` |

### 13.2 Stage 1 cross-check

| What to check | How | Expected |
| :--- | :--- | :--- |
| Active HTML/PDF files exist | `(Get-ChildItem data\notifications\html).Count` and `...\pdfs` | Non-zero, matching catalogue |
| Catalogues updated | `.\venv\Scripts\python.exe -c "import json; print(len(json.load(open('data/active_notifications.json', encoding='utf-8'))))"` | Matches ingested count |
| SQLite rows | Query `active_notifications`, `withdrawn_circulars`, `circular_link_details` via Python sqlite3 | Rows present |
| PDF validity | Python check first four bytes `%PDF` for all PDFs | Zero bad PDFs |
| Checkpoints/reports | `Get-ChildItem data\checkpoints -Recurse` | Files present |

### 13.3 Stage 2 cross-check

| What to check | How | Expected |
| :--- | :--- | :--- |
| Log summary | `Get-Content logs\preprocessing.log -Tail 5` | `=== PREPROCESSING SUMMARY === ... failed=0` |
| Markdown and JSON count | `(Get-ChildItem data\processed\markdown\active -Filter *.md).Count` etc. | Match number of processed documents |
| No unresolved anchors | `Select-String -Path data\processed\markdown\*\*.md -Pattern '\[\[(IMAGE|TABLE)_REF'` | No matches |
| JSON packet sanity | Load a JSON file and print `doc_uid`, counts, length | Valid values |
| Checkpoint states | Count statuses in `preprocess_checkpoint.json` | Mostly `PREPROCESSED`/`DB_SAVED`, no failures for normal inputs |
| DB sync | `SELECT COUNT(*) FROM circulars;` plus image/table counts | Matches JSON packets |
| Image files exist | `(Get-ChildItem data\processed\images -Recurse -File).Count` | Matches `circular_images` rows |

### 13.4 Stage 3 cross-check

| What to check | How | Expected |
| :--- | :--- | :--- |
| Run summary | Final lines of `logs/pipeline.log` | `failed=0`, `Overall verification: PASS` |
| Verification report | Latest `storage_verification_*.md` | All 15 checks `PASS` |
| Report details | In report | Documents/chunks/embedded counts match DB |
| Chunk counts | `SELECT COUNT(*), COUNT(embedding) FROM circular_chunks;` | Equal numbers | 
| Provenance | `SELECT embedding_model, embedding_dim, COUNT(*) ... GROUP BY 1,2;` | One row: `BAAI/bge-m3`, `1024`, all chunks |
| Revision | `SELECT COUNT(*) FROM circular_chunks WHERE embedding_revision IS NULL OR embedding_revision='unresolved';` | `0` |
| Normalization | Report row `embeddings_normalized` | `PASS` |
| Chunk size sanity | `SELECT MIN(token_count), ROUND(AVG(token_count))::int, MAX(token_count) FROM circular_chunks;` | Max <= 1024 (model window); target around <= 940 including overlap |
| Index and source count | `SELECT COUNT(*) FROM circular_chunks; SELECT COUNT(*) FROM circulars;` | Chunks > 0; every doc expected to have chunks |
| Stage ledger | `SELECT stage, status, COUNT(*) FROM pipeline_stage_runs GROUP BY 1,2;` | `SUCCESS`/`SKIPPED` dominate; `FAILED` 0 for healthy run |
| Cache size | `.\venv\Scripts\python.exe -c "import sqlite3; print(sqlite3.connect('data/processed/checkpoints/embedding_cache.sqlite').execute('SELECT COUNT(*) FROM embeddings').fetchone()[0])"` | Similar to or slightly above chunk count |
| Embedding output check | `SELECT COUNT(*) FROM circular_chunks WHERE vector_dims(embedding) <> 1024;` | `0` |
| Keyword index exists | `\di` in psql or query | `idx_chunks_tsv`, `idx_chunks_embedding_hnsw` present |

### 13.5 Standard SQL cross-check queries

```sql
-- Documents by lifecycle
SELECT lifecycle_status, COUNT(*) FROM circulars GROUP BY 1;

-- Chunks and embeddings
SELECT COUNT(*) AS total_chunks, COUNT(embedding) AS embedded_chunks FROM circular_chunks;

-- Embedding provenance
SELECT embedding_model, embedding_dim, COUNT(*) FROM circular_chunks GROUP BY 1,2;

-- Chunk sizes
SELECT MIN(token_count) AS min_tok, ROUND(AVG(token_count))::int AS avg_tok, MAX(token_count) AS max_tok
FROM circular_chunks;

-- Stage totals
SELECT stage, COUNT(*) FROM pipeline_stages GROUP BY 1 ORDER BY 1;

-- Stage runs history
SELECT stage, status, COUNT(*), ROUND(AVG(duration_ms)) AS avg_ms
FROM pipeline_stage_runs GROUP BY 1,2 ORDER BY 1,2;

-- Image extraction status
SELECT status, COUNT(*) FROM image_extractions GROUP BY 1;

-- Documents with missing embeddings
SELECT c.doc_uid, COUNT(*) FILTER (WHERE c.embedding IS NULL) AS missing
FROM circular_chunks c GROUP BY 1 HAVING COUNT(*) FILTER (WHERE c.embedding IS NULL) > 0;
```

---

## 14. Expected outputs at each stage

### 14.1 Stage 1 — Raw ingestion

| Output | Location | Expected |
| :--- | :--- | :--- |
| Active raw HTML | `data/notifications/html/notification_<id>.html` | One file per active notification with HTML |
| Active PDFs | `data/notifications/pdfs/notification_<id>.pdf` | Genuine `%PDF` files |
| Withdrawn raw HTML | `data/html/circular_<id>.html` | One file per linked withdrawn circular |
| Withdrawn PDFs | `data/pdfs/*.pdf` | When `--save-pdf` was used |
| Catalogues | `data/active_notifications.json/.csv`, `data/all_withdrawn_circulars.json/.csv` | Metadata + local paths |
| Withdrawn details | `data/circular_link_details.csv/.jsonl`, SQLite | Metadata + text |
| SQLite DB | `data/rbi_withdrawn_circulars.db` | All raw tables populated |
| Reports | `data/checkpoints/reports/` | Per-document JSON |

### 14.2 Stage 2 — Preprocessing

| Output | Location | Expected |
| :--- | :--- | :--- |
| Clean Markdown | `data/processed/markdown/<active|withdrawn>/<doc_uid>.md` | YAML frontmatter + status banner + content |
| JSON packet | `data/processed/json/<active|withdrawn>/<doc_uid>.json` | Full `PreprocessedDocument` object |
| Images | `data/processed/images/<active|withdrawn>/<circular_id>/...` | Genuine images only, atomically saved |
| Checkpoint | `data/processed/checkpoints/preprocess_checkpoint.json` | Per-doc status and summary |
| Reports | `data/processed/checkpoints/reports/<doc_uid>.json` | One JSON per document |
| Log | `logs/preprocessing.log` | One line per document + final summary |
| PostgreSQL | `circulars`, `circular_images`, `circular_tables`, `preprocessing_checkpoints` | Rows match processed packets |

### 14.3 Stage 3 — Storage

| Output | Location | Expected |
| :--- | :--- | :--- |
| Enhanced Markdown | `data/processed/markdown_enhanced/<active|withdrawn>/<doc_uid>.md` | Image blocks wrapped in `IMAGE_START`/`IMAGE_END` |
| Chunk audit files | `data/processed/chunks/<active|withdrawn>/<doc_uid>.jsonl` | One JSON line per chunk |
| Chunks + vectors | PostgreSQL `circular_chunks` | Every row has `embedding`, model, dim, revision |
| Image extraction table | PostgreSQL `image_extractions` | One row per image with status/boundaries |
| Stage state | `pipeline_stages`, `pipeline_stage_runs` | Latest stage + full attempt history |
| Stage mirror | `data/processed/checkpoints/pipeline_stages.json` | Local progress snapshot |
| Vector cache | `data/processed/checkpoints/embedding_cache.sqlite` | Cached vectors keyed by model/rev/dim/sha |
| Verification report | `data/processed/checkpoints/reports/storage_verification_<timestamp>.md` | PASS/FAIL per check |
| Log | `logs/pipeline.log` | Per-document lines + final summary |

### 14.4 Current verified results (17 Dec 2026)

From `data/processed/checkpoints/reports/storage_verification_20261217_082237.md`:

- Documents in run: **688**
- Total chunks: **3,509**
- Embedded chunks: **3,509**
- Embedding model: `BAAI/bge-m3` (1024-d, local)
- Failed images: **0**
- Overall: **PASS**

| Check | Result | Detail |
| :--- | :--- | :--- |
| documents_present | PASS | 688/688 circulars |
| no_orphan_chunks | PASS | 0 orphan chunks |
| no_empty_chunks | PASS | 0 empty chunks |
| unique_chunk_indices | PASS | 0 duplicated (doc,index) |
| contiguous_chunk_indices | PASS | 0 docs with gaps |
| chunk_metadata_present | PASS | 0 chunks missing status/heading |
| embeddings_present | PASS | 0/3509 chunks missing embedding |
| embedding_dim_consistent | PASS | 0 chunks wrong dim (expected 1024) |
| embedding_model_consistent | PASS | 0/3509 vectors not from BAAI/bge-m3 |
| embedding_provenance_dim | PASS | 0/3509 vectors with wrong embedding_dim column |
| embedding_revision_recorded | PASS | 0/3509 vectors missing a resolved revision |
| embeddings_normalized | PASS | 0/3509 vectors deviate from unit norm by >0.01 |
| image_boundaries_present | PASS | 0/43 images missing boundaries |
| stage_counts_match | PASS | 0 docs with count mismatch |
| retrievable_by_circular_id | PASS | 3509 chunks linked to a circular_id |

---

## 15. Troubleshooting and frequently asked questions

### 15.1 Common problems

| Symptom | Likely cause | Fix |
| :--- | :--- | :--- |
| `No module named torch` (or other package) | Dependencies not installed in the project venv | Run the three install commands in section 4.4 using `.\venv\Scripts\python.exe -m pip ...` |
| `psycopg2.OperationalError` / connection refused | PostgreSQL container not running, wrong port, or wrong password | `docker start rbi-pgvector`; check `docker ps`; ensure `.env` has `PGPORT=5433`, matching credentials |
| `password authentication failed` | `.env` password differs from Docker container password | Update `PGPASSWORD` in `.env` (or recreate container with matching password) |
| `Embedding dimension mismatch` | `EMBED_DIM` does not match model output | Set `EMBED_DIM=1024` for BGE-M3 |
| `column "embedding_model" does not exist` | Old schema | Re-run any pipeline command; `ensure_schema()` migrates automatically |
| `pipeline_stage_runs_doc_uid_fkey` violation | A brand-new document was selected before its `circulars` row existed | Already fixed: orchestrator inserts document row before opening LOADED stage run; ensure you are on current code |
| Model download is slow | First run downloads ~2.2 GB | Wait once; it is cached under the Hugging Face cache folder |
| `vector_norm() unavailable` | Older pgvector build | Check is skipped safely; upgrade pgvector image to 0.8+ (the `pg18` image includes it) |
| Verification fails `embeddings_present` | Migration cleared vectors, or interrupted run | Run with `--reembed` |
| Ctrl+C during a long run | Interrupted | Run the same command again; checkpoints/artifacts resume from where it stopped |
| PowerShell shows red `NativeCommandError` during embedding | Cosmetic progress output on stderr | Ignore the red text; check `Overall verification: PASS` |
| Docker name-clash error on `docker run` | Container already created | Use `docker start rbi-pgvector` instead |
| `run_preprocessing.py` can't connect to PG | `.env` port mismatch with Docker | Use `PGPORT=5433` (or whatever host port your container is mapped to) |

### 15.2 FAQ

**Do I need an internet connection?**  
Only the first time to install packages and download the BGE-M3 model. After that, the storage pipeline runs fully offline.

**Do I need paid API keys?**  
No. Embeddings run locally with BGE-M3 at zero cost. API keys are optional only for the vision VLM and Stage-2 agent enrichment; without them the pipeline uses deterministic/offline fallbacks.

**How long does it take?**  
Preprocessing is fast (seconds per circular). Embedding is CPU-heavy: minutes per batch; the largest master circular took ~24 minutes. Re-runs skip unchanged work.

**Can I add new circulars later?**  
Yes: ingest raw files (Stage 1) for the new circulars, run Stage 2 for them, then run Stage 3 (it discovers new JSON packets and processes only new work).

**Why is the verification `VERIFIED` stage set even with `--verify-only`?**  
The CLI marks selected documents `VERIFIED` after verification. In a processing run only documents whose processing status is `OK` are marked; in `--verify-only` every selected document is marked.

**Where is the database "truth"?**  
PostgreSQL in Docker (`rbi-pgvector` container, database `rbi_circulars`). Files under `data/processed/` are readable copies and audit artifacts.

**What does `doc_uid` mean?**  
The stable document identifier (`active_<id>` or `withdrawn_<id>`) used across files and database rows.

**What if I change the embedding model or dimension?**  
Update `.env` and re-run; the schema migration converts the vector column, clears stale vectors and resets affected documents to `CHUNKED` so they are re-embedded safely.

**What is not implemented?**  
Retrieval, reranking, answer generation and any chat UI. The database is prepared for those future steps (embeddings, `tsv` keyword search column, indexes, citations metadata).

---

## 16. Current verified state

As of **17 December 2026**:

- **688 documents** processed and stored (active + withdrawn, 2025–2026 scope).
- **3,509 chunks**, all embedded.
- **43 images** tracked, 0 failed.
- All chunks use `BAAI/bge-m3` at revision `5617a9f61b028005a4858fdac845db406aefb181`, 1024 dimensions, unit-normalized.
- Verification report: `data/processed/checkpoints/reports/storage_verification_20261217_082237.md` — **PASS (15/15)**.
- Embedding cache: `data/processed/checkpoints/embedding_cache.sqlite`.
- Latest log: `logs/pipeline.log`.

---

## 17. Summary of what was built and why

1. **Raw ingestion** preserves RBI content in both HTML and PDF form, in a resumable, field-separated store, so processing never depends on live RBI availability.
2. **Modular preprocessing** resolves source differences, removes website noise, archives images, converts tables (including merged cells) into structured forms, extracts verbatim text, and emits both human-readable Markdown and machine-readable JSON packets.
3. **Token-aware chunking** keeps tables and image blocks structurally meaningful, splits only oversized units safely, uses the model's own tokenizer for exact counts, and carries token-exact prose overlap between chunks.
4. **Local BGE-M3 embeddings** produce normalized 1024-dimensional vectors at zero API cost, with a provenance-keyed SQLite cache so unchanged text is never re-embedded.
5. **PostgreSQL + pgvector storage** keeps document metadata, chunks, vectors, images, tables and per-attempt stage history together, with safe migrations and provenance tracking.
6. **Stage ledger and verification** make every step auditable and confirm the stored corpus meets structural, vector-dimension, normalization, provenance and traceability checks before the storage stage is considered complete.
