# RBI Circulars → AI Knowledge Base — Complete Setup & Understanding Guide

**One file. Everything. Start to finish.**

This guide is written so that **anyone** — including someone who has never used
Python, Docker, or a database — can set up the project and understand exactly
what every file, command, and stage does, in the correct order.

It covers:

1. What the project is, in plain words
2. What you need before you start
3. One-time setup (Python, packages, Docker, database)
4. Where and how Docker runs, and what happens behind it
5. The full data journey (files → database), step by step
6. Every file and folder, explained
7. The storage pipeline stage by stage (what, why, input, output, how to check)
8. Every command to run, in order, with what to expect
9. How the data is stored and how to inspect it yourself (SQL + files)
10. Verification, troubleshooting, cost, and what comes next

> **Reading tip:** Sections 1–5 are for setup. Sections 6–8 are for
> understanding the internals. Sections 9–13 are for running and checking.
> A glossary is at the end.

---

## Table of contents

- [0. How to read this guide](#0-how-to-read-this-guide)
- [1. What this project is (plain words)](#1-what-this-project-is-plain-words)
- [2. The four phases of the project](#2-the-four-phases-of-the-project)
- [3. Concepts dictionary (non-technical)](#3-concepts-dictionary-non-technical)
- [4. Before you start (prerequisites)](#4-before-you-start-prerequisites)
- [5. One-time setup, step by step](#5-one-time-setup-step-by-step)
- [6. Docker explained (what runs where)](#6-docker-explained-what-runs-where)
- [7. Project map — every folder and file](#7-project-map--every-folder-and-file)
- [8. The data journey, stage by stage](#8-the-data-journey-stage-by-stage)
- [9. How to run everything (commands in order)](#9-how-to-run-everything-commands-in-order)
- [10. How data is stored (files + database)](#10-how-data-is-stored-files--database)
- [11. Inspect the data yourself](#11-inspect-the-data-yourself)
- [12. Verification — what "PASS" means](#12-verification--what-pass-means)
- [13. Configuration reference (.env)](#13-configuration-reference-env)
- [14. Current verified state of the project](#14-current-verified-state-of-the-project)
- [15. Troubleshooting](#15-troubleshooting)
- [16. Cost and performance](#16-cost-and-performance)
- [17. What comes next (the chat/retrieval stage)](#17-what-comes-next-the-chatretrieval-stage)
- [18. Glossary](#18-glossary)
- [19. Other documents in this repo](#19-other-documents-in-this-repo)

---

## 0. How to read this guide

| Symbol | Meaning |
| :--- | :--- |
| 📁 | A folder |
| 📄 | A file |
| ▶ | A command you can copy-paste into PowerShell |
| 💡 | A tip or "why this matters" |
| ⚠ | A warning (do not skip) |
| ✅ | A check you can perform to confirm success |
| 🕐 | Approximate time |

**Where to type commands:** open **Windows PowerShell** (press `Win`, type
`powershell`, press Enter). The project lives at `D:\rbi-circulars-chatbot`.
Every command below assumes you first run:

```powershell
cd D:\rbi-circulars-chatbot
```

---

## 1. What this project is (plain words)

The **Reserve Bank of India (RBI)** publishes hundreds of *circulars* — official
rules for banks. They are long (10–100+ pages), full of tables, formulas and
scanned images, and they arrive as web pages and PDFs.

Humans cannot read them all to answer a single question. This project turns all
of that into a **searchable AI knowledge base** so that later a chatbot can
answer questions like:

> *"What does RBI say about credit protection in securitisations?"*

…and point to the **exact paragraph** in the **exact circular** that supports the
answer.

To do that, the project runs a **pipeline**:

```
Download (once)  →  Clean & extract (once)  →  Cut into chunks  →  Convert to numbers  →  Store in a database
     raw web              Markdown + JSON          chunks           "embeddings"          PostgreSQL + pgvector
```

The last three steps — **chunking, embeddings, and storage** — are the part
completed and documented here. Embeddings are produced by a **free, local AI
model (BGE-M3)** running on your own computer. **No API keys, no payments** are
needed for them.

---

## 2. The four phases of the project

```mermaid
flowchart TD
    A["Phase A — Raw ingestion<br/>Download HTML + PDF from RBI"] --> B["Phase B — Preprocessing<br/>Extract clean text, images, tables"]
    B --> C["Phase C — Storage pipeline<br/>Chunk → Embed → PostgreSQL/pgvector"]
    C --> D["Phase D — Retrieval layer<br/>Hybrid search + rerank -> cited evidence"]
    style C fill:#d8f0d8,stroke:#2e7d32,stroke-width:2px
    style D fill:#d8f0d8,stroke:#2e7d32,stroke-width:2px
```

| Phase | Status | What it produces | Run by |
| :--- | :--- | :--- | :--- |
| **A. Raw ingestion** | Done | `data/notifications/html/*.html`, `data/notifications/pdfs/*.pdf`, downloaded withdrawn-circular HTML | `ingest_notifications.py`, `download_all_contents.py`, `extract_withdrawn_circulars.py`, `scrape_circular_details.py` |
| **B. Preprocessing** | Done | Clean Markdown + JSON packet (with images/tables) | `run_preprocessing.py` |
| **C. Storage pipeline** | **Done** | Chunks + 1024-d vectors inside PostgreSQL | `run_pipeline.py` |
| **D. Retrieval / chat** | **Retrieval layer done; answer layer next** | Ranked ACTIVE-only evidence with citations (no answer generation yet) | `run_retrieval.py` — see [`docs/RETRIEVAL_GUIDE.md`](docs/RETRIEVAL_GUIDE.md) |

**In one sentence per phase**

- **A:** visits RBI web pages, saves the page HTML and the official PDF, and
  records metadata in a catalog.
- **B:** reads the saved HTML/PDF and writes a clean Markdown document plus a
  JSON "packet" that lists every image and table.
- **C:** loads that packet, cleans it, cuts it into overlapping pieces
  (*chunks*), converts each chunk into 1024 numbers (*an embedding*), and stores
  everything in PostgreSQL so similarity search is possible.
- **D:** takes a user's question, embeds it with the same BGE-M3 model, combines
  vector + keyword + quoted-ID search over **ACTIVE** circulars only, reranks locally,
  and returns the best chunks with citations; the answer-generation layer comes next.

---

## 3. Concepts dictionary (non-technical)

Read this once; the rest of the guide uses these words.

| Term | Simple meaning |
| :--- | :--- |
| **HTML** | The code behind a web page. The circular's text lives inside it. |
| **PDF** | A printable document file. RBI often publishes the official version as a PDF. |
| **Markdown** | A simple text format with `#` for headings and a vertical bar for tables. Human-readable. This project's "clean text". |
| **JSON** | A structured text format for data (`{"title": "...", "images": [...]}`). Computers read it; it also lists images/tables. |
| **Packet** | Our name for the JSON file that describes one circular and its images/tables. |
| **Token** | A piece of a word. "Regulation" might be 2–3 tokens. AI models count in tokens, not letters. |
| **Chunk** | A slice of a document of a chosen token size (here, about 800 tokens) that is stored and searched as one unit. |
| **Overlap** | Repeating the last ~140 tokens of one chunk at the start of the next, so nothing is cut in half and meaning is not lost at the boundary. |
| **Embedding / vector** | A list of numbers (here 1024 of them) that represents the *meaning* of text. Similar meanings produce similar numbers. |
| **Dimension** | How many numbers are in a vector. BGE-M3 = **1024**. |
| **Cosine similarity** | A number (0–1) saying how similar two vectors are. 1 = identical meaning. |
| **HNSW index** | A fast lookup structure for "find the most similar vectors" without scanning everything. |
| **PostgreSQL** | A free, professional database program that stores tables of rows. |
| **pgvector** | An add-on that lets PostgreSQL store and search vectors (embeddings). |
| **Schema** | The blueprint of the database: which tables and columns exist and how they relate. |
| **Table / Row / Column** | Like a spreadsheet: a table has columns (fields) and rows (records). |
| **Primary key (PK)** | The unique identifier of a row (e.g., `doc_uid`). |
| **Foreign key (FK)** | A link from one table's row to another table's row (e.g., a chunk belongs to a circular). |
| **Docker** | A tool that runs software inside a sealed "box" (container) so it works the same on every computer. |
| **Container** | A running instance of that box. Here it runs PostgreSQL + pgvector. |
| **Image (Docker)** | The template used to create a container (here `pgvector/pgvector:pg18`). |
| **Volume** | A permanent storage area for a container, so data survives stop/restart. Here `rbi_pgdata`. |
| **Port mapping** | Connecting a port on your PC (5433) to a port inside the container (5432) so programs can talk to it. |
| **SHA-256 hash** | A short fingerprint of text. Same text → same hash; used to detect changes and to cache work. |
| **Cache** | A store of already-computed results so they are not recomputed. Here: embeddings cache. |
| **Checkpoint** | A saved "we already got this far" marker so a re-run can skip finished work. |
| **Idempotent** | Running it twice gives the same result, without duplicates or double cost. |
| **Worker / parallelism** | Doing several documents at the same time instead of one after another. |
| **VLM** | "Vision Language Model" — an AI that can read images. Used only for hard images, and optional. |
| **OCR** | "Optical Character Recognition" — reading text out of an image. |
| **RAG** | "Retrieval-Augmented Generation" — find relevant text first, then let an AI write the answer from it. |

---

## 4. Before you start (prerequisites)

| Requirement | Why | How to check |
| :--- | :--- | :--- |
| Windows 10/11 | The project was set up on Windows | — |
| **Python 3.12** | Runs all the scripts | `python --version` |
| **Docker Desktop** | Runs the PostgreSQL database | open Docker Desktop; a whale icon appears in the taskbar |
| ~10 GB free disk | Python packages (~2 GB), the AI model (~2.2 GB), database (~21 MB), data files | Windows → Storage |
| Internet (first time only) | To install packages and download the AI model once | — |
| No GPU needed | Everything runs on CPU | — |

**About the GPU:** a graphics card can speed up embeddings, but this machine's
GTX 1650 driver (`451.67`) is too old for modern PyTorch CUDA builds, so the
project uses **CPU-only** PyTorch. That is fully functional, just slower
(seconds per chunk). See [section 16](#16-cost-and-performance).

---

## 5. One-time setup, step by step

Do these **once**. Later you only run the commands in [section 9](#9-how-to-run-everything-commands-in-order).

### Step 5.1 — Get the project onto the computer

The project folder is `D:\rbi-circulars-chatbot`. If you moved it from
somewhere else, just make sure your terminal is inside it:

```powershell
cd D:\rbi-circulars-chatbot
```

### Step 5.2 — Create the virtual environment ("a private toolbox")

A *virtual environment* is a private box of Python packages for this project
only, so it cannot conflict with anything else on your PC.

```powershell
python -m venv venv
```

That creates the folder `venv\`. ✅ Check: `Test-Path .\venv\Scripts\python.exe` should print `True`.

> You do **not** need to "activate" the environment. Every command in this guide
> calls `.\venv\Scripts\python.exe` directly, which always uses the project's
> private toolbox.

### Step 5.3 — Install the required packages

There are two lists of packages:

| File | Contents | Used for |
| :--- | :--- | :--- |
| `requirements.txt` | `requests`, `beautifulsoup4`, `python-dotenv`, `pillow`, `pymupdf`, `pdfplumber` | Ingestion (Phase A) |
| `requirements-preprocess.txt` | The above **plus** `psycopg2-binary` (PostgreSQL driver), `google-genai` (optional vision), `torch`, `sentence-transformers`, `transformers`, `numpy` | Preprocessing + storage pipeline (Phases B & C) |

Install CPU PyTorch first (smaller, no CUDA needed), then everything else:

```powershell
.\venv\Scripts\python.exe -m pip install --upgrade pip
.\venv\Scripts\python.exe -m pip install torch --index-url https://download.pytorch.org/whl/cpu
.\venv\Scripts\python.exe -m pip install -r requirements-preprocess.txt
```

🕐 First time: 5–15 minutes depending on internet speed.

✅ Check:

```powershell
.\venv\Scripts\python.exe -c "import torch, sentence_transformers, transformers, psycopg2; print('torch', torch.__version__)"
```

Expected: something like `torch 2.15.0+cpu`.

### Step 5.4 — Start Docker Desktop (this is where Docker "starts")

1. Open the **Start menu**, search **Docker Desktop**, and launch it.
2. Wait until the whale icon in the taskbar (bottom-right) is **steady**
   (not animating) and says *"Docker Desktop is running"*.
3. That's it — Docker is now ready to host the database.

```powershell
# Confirm Docker is alive:
docker version
```

If you see a `Server` section, Docker is running. If you see
*"error during connect"*, Docker Desktop is not started yet.

### Step 5.5 — Create the database container (once)

The database runs inside a container named **`rbi-pgvector`** using the image
**`pgvector/pgvector:pg18`** (PostgreSQL 18 **with** pgvector already inside).

```powershell
docker run -d --name rbi-pgvector `
  -e POSTGRES_USER=postgres `
  -e POSTGRES_PASSWORD=rbi_local_pass `
  -e POSTGRES_DB=rbi_circulars `
  -p 5433:5432 `
  -v rbi_pgdata:/var/lib/postgresql `
  pgvector/pgvector:pg18

# Enable the vector extension (needed once per database):
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "CREATE EXTENSION IF NOT EXISTS vector;"
```

If the container already exists you will get a name-clash error; then just run:

```powershell
docker start rbi-pgvector
```

✅ Check:

```powershell
docker ps --filter name=rbi-pgvector
```

You should see `rbi-pgvector ... Up ... 0.0.0.0:5433->5432/tcp`.

> ⚠ You only create the container **once**. After a PC restart, the container
> stops; start it again with `docker start rbi-pgvector`. The data is safe in the
> volume `rbi_pgdata` (see [section 6](#6-docker-explained-what-runs-where)).

### Step 5.6 — Create the `.env` configuration file

`.env` is a plain text file of settings. A template `\.env.example` exists, but
the real project uses port **5433** (Docker), so create/verify `.env` looks like
this (only the PostgreSQL part is mandatory):

```ini
# --- PostgreSQL (the Docker container on port 5433) ---
PGHOST=localhost
PGPORT=5433
PGDATABASE=rbi_circulars
PGUSER=postgres
PGPASSWORD=rbi_local_pass

# --- Optional: external vision model for hard images only (never for embeddings) ---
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

# --- Optional image (VLM) settings ---
GEMINI_VLM_MODEL=gemini-2.5-flash
GEMINI_EMBED_MODEL=gemini-embedding-001
```

> ⚠ **Secrets:** `GEMINI_KEYS` / `API_KEYS` (if you add them) are personal API
> keys. Never share `.env`, never paste keys into chat, and never run
> `test_env.py` on a shared screen — it prints keys in full.
> Embeddings do **not** need any key.

Full meaning of every variable is in [section 13](#13-configuration-reference-env).

### Step 5.7 — Create the database tables (schema)

The code can create/upgrade every table automatically. Just run any pipeline
command once (it calls `ensure_schema()`), e.g.:

```powershell
.\venv\Scripts\python.exe run_pipeline.py --limit 1 --verify-only
```

Expected log line: `Pipeline schema verified (vector dim=1024).`

✅ Check the tables exist:

```powershell
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "\dt"
```

You should see 8 tables and 2 views (details in [section 10](#10-how-data-is-stored-files--database)).

**Setup is complete.** Now read [section 6](#6-docker-explained-what-runs-where)
to understand Docker, then [section 9](#9-how-to-run-everything-commands-in-order)
to run the project.

---

## 6. Docker explained (what runs where)

### Where exactly do you "start Docker"?

- You start the **Docker Desktop application** (Start menu → Docker Desktop).
- Docker Desktop starts a background service (the "Docker engine").
- That engine starts **containers**. Our container `rbi-pgvector` runs
  PostgreSQL + pgvector.

Think of it as:

```
Your PC
 └── Docker Desktop (the app, must be running)
      └── Docker engine (background service)
           └── Container "rbi-pgvector"  ← PostgreSQL 18 + pgvector running here
                └── Volume "rbi_pgdata"  ← your data lives here, permanently
```

### What happens behind the scenes

| Piece | What it is | Why we use it |
| :--- | :--- | :--- |
| **Image `pgvector/pgvector:pg18`** | A frozen template containing PostgreSQL 18 **and** the pgvector add-on | Avoids manually installing/compiling pgvector on Windows |
| **Container `rbi-pgvector`** | A running copy of that image | The actual database server |
| **Volume `rbi_pgdata`** | A named disk area Docker keeps for this project | Data survives stopping/restarting/deleting the container |
| **Port `5433:5432`** | Your PC's port 5433 → container's 5432 | Prevents clashes with any normal PostgreSQL on 5432; the app connects to `localhost:5433` |

### The connection chain

```
Python code  →  reads .env  →  connects to localhost:5433
     →  Docker forwards to container port 5432
          →  PostgreSQL 18 + pgvector answers
               →  rows read/written in volume rbi_pgdata
```

### Everyday Docker commands

```powershell
docker start rbi-pgvector                 # after a reboot: start the database
docker stop  rbi-pgvector                 # stop safely (data is kept)
docker ps --filter name=rbi-pgvector      # is it running?
docker logs  rbi-pgvector                 # database logs (troubleshooting)

# Open an interactive SQL shell inside the container:
docker exec -it rbi-pgvector psql -U postgres -d rbi_circulars
#   ... type SQL ...
# \q   <- quit
```

### Backup and restore (optional but good practice)

```powershell
# Backup the whole database to a file
docker exec rbi-pgvector pg_dump -U postgres rbi_circulars > backup_rbi.sql

# Restore it later
Get-Content backup_rbi.sql | docker exec -i rbi-pgvector psql -U postgres -d rbi_circulars
```

> ⚠ `docker rm rbi-pgvector` deletes the container but **keeps** the volume
> (data survives). `docker volume rm rbi_pgdata` **deletes your data** — do not
> run it unless you truly want a clean slate.

📄 See also `docs/DATABASE_STORAGE_GUIDE.md` for a database-only deep dive.

---

## 7. Project map — every folder and file

### 7.1 Top level (`D:\rbi-circulars-chatbot`)

```text
rbi-circulars-chatbot/
├── .env                        # your settings (ports, model, optional API keys)  ← keep private
├── .env.example                # template of settings
├── README.md                   # ingestion overview (Phase A)
├── SETUP_GUIDE.md              # ← THIS FILE: full setup + understanding
├── imp-15-12.md                # implementation notes for the storage pipeline (Phase C)
├── preprocess-storage.md       # preprocessing + storage walkthrough (partly historical)
├── docs/                       # database guide + exported schema CSVs
├── data/                       # all downloaded and generated data
├── src/                        # all the Python code
│   ├── preprocessing/          #   Phase B code
│   ├── pipeline/               #   Phase C code  ★ the storage pipeline
│   └── retrieval/              #   Phase D code  ★ the search/retrieval layer
├── evaluation/                 # evaluation question set (qa_set.csv)
├── docs/                       # database + retrieval guides and schema CSVs
├── logs/                       # pipeline.log, preprocessing.log
├── venv/                       # the private Python toolbox
├── experiments/                # research notebooks kept for reference
├── issues/                     # noted problems/findings
├── requirements.txt            # Phase A packages
├── requirements-preprocess.txt # Phases B+C packages
└── <root scripts>.py           # entry-point scripts (see below)
```

### 7.2 Root entry-point scripts (what you actually run)

| File | Phase | What it does | Typical command |
| :--- | :--- | :--- | :--- |
| `ingest_notifications.py` | A | Downloads active circulars (2025–2026): saves HTML + official PDF, extracts text, records metadata | `.\venv\Scripts\python.exe ingest_notifications.py --years 2025,2026 --workers 2` |
| `extract_withdrawn_circulars.py` | A | Scrapes the withdrawn-circulars catalog (≈10,800 records) | `.\venv\Scripts\python.exe extract_withdrawn_circulars.py` |
| `scrape_circular_details.py` | A | Classifies withdrawn entries and follows their links | `.\venv\Scripts\python.exe scrape_circular_details.py` |
| `download_all_contents.py` | A | Downloads withdrawn-circular HTML bodies | `.\venv\Scripts\python.exe download_all_contents.py` |
| `run_preprocessing.py` | **B** | Turns HTML/PDF into clean **Markdown + JSON packet** (+ images, tables); optionally loads into PostgreSQL | `.\venv\Scripts\python.exe run_preprocessing.py --all --scope active --load-pg` |
| `run_pipeline.py` | **C** | The storage pipeline: **LOADED → PREPROCESSED → CHUNKED → EMBEDDED → STORED → VERIFIED** | `.\venv\Scripts\python.exe run_pipeline.py --all --workers 4` |
| `run_retrieval.py` | **D** | Local retrieval CLI (no API keys): `ask`, `audit-identity`, `evaluate`; ACTIVE circulars only | `.\venv\Scripts\python.exe run_retrieval.py ask "What are the LCR requirements?"` |
| `analyze_corpus.py` | helper | Reports corpus statistics | `.\venv\Scripts\python.exe analyze_corpus.py` |
| `check_urls.py` | helper | Validates that catalog URLs respond | `.\venv\Scripts\python.exe check_urls.py` |
| `inspect_notification_page.py` | helper | Debug: dumps one RBI page's structure | — |
| `save_sample_html.py` | helper | Saves sample HTML for experiments | — |
| `test_env.py` | helper | ⚠ Prints API keys from `.env` — **do not run/shared it** | — |
| `test_parallel_fetch.py`, `test_parser.py` | helper | Small tests for fetching/parsing | — |

### 7.3 `src/preprocessing/` — Phase B code

| File | Responsibility (plain words) |
| :--- | :--- |
| `config.py` | Paths + PostgreSQL credentials + optional LLM settings |
| `source_router.py` | Decides which circulars to process (scope/years/limit) and how (HTML vs PDF covering letter) |
| `text_cleaner.py` | Converts HTML DOM into Markdown blocks; extracts clean PDF text; builds a synthetic metadata card when there is no HTML |
| `image_extractor.py` | Finds images, saves them to disk, maps them to DOM anchors, detects watermarks |
| `table_extractor.py` | Finds and extracts tables (Markdown/HTML/JSON), flags complex merged cells |
| `markdown_assembler.py` | Assembles the final `PreprocessedDocument` and writes the `.md` + `.json` packet |
| `agent_router.py` | Optional external agent for tricky tables/images (offline/placeholder fallback) |
| `pg_loader.py` | Loads the JSON packet into PostgreSQL (`circulars`, `circular_images`, `circular_tables`) |
| `checkpoint.py` | Remembers what was already preprocessed (skip on re-run) and sets up logging |
| `schema.sql` | The **pre-vector** tables: `circulars`, `circular_images`, `circular_tables`, `preprocessing_checkpoints` + 2 views |

### 7.4 `src/pipeline/` — Phase C code ★ (the core of this guide)

| File | Responsibility (plain words) |
| :--- | :--- |
| `__init__.py` | Marks the folder as a Python package |
| `config.py` | All settings: paths, chunk sizes, embedding model, image methods, the stage list |
| `document_loader.py` | Finds the JSON packets + Markdown on disk and returns them in a deterministic order |
| `cleaning.py` | Safe cleanup: whitespace, `&nbsp;`, zero-width characters. **Never rewrites meaning** |
| `metadata.py` | Normalises metadata and validates required fields (missing stays empty, nothing invented) |
| `image_tracking.py` | Processes every image independently, tries cheap methods first, wraps it with `IMAGE_START/END` markers |
| `chunking.py` | Splits Markdown into atomic units and packs them into **800-token chunks with 140-token overlap**; splits only oversized tables |
| `embeddings.py` | Loads **BGE-M3**, batches inference, L2-normalises vectors, validates dimension, caches vectors in SQLite |
| `llm_client.py` | Optional remote client (key rotation) used only for the **image** vision fallback — **never** for embeddings |
| `db.py` | Opens PostgreSQL connections and applies/upgrades both schemas; handles the `768→1024` dimension migration |
| `repository.py` | All SQL reads/writes: chunks, image extractions, stage counters, stage-run ledger, embeddings |
| `orchestrator.py` | Runs the stages per document, records timing/errors, manages the worker pool and resume logic |
| `checkpoint.py` | Fast local JSON resume file (`pipeline_stages.json`), written atomically |
| `verification.py` | Runs the 15 quality checks and renders the Markdown report |
| `schema.sql` | The **pipeline** tables: `image_extractions`, `circular_chunks`, `pipeline_stages`, `pipeline_stage_runs` |
| `logging_utils.py` | Sets up logging to screen and `logs/pipeline.log` |

### 7.5 `data/` — where everything is kept

```text
data/
├── active_notifications.csv / .json          # catalog of active circulars
├── all_withdrawn_circulars.csv / .json       # catalog of withdrawn circulars
├── rbi_withdrawn_circulars.db                # SQLite catalog (~201 MB) for Phase A
├── notifications/
│   ├── html/    (605 files)                  # raw HTML of active circulars
│   └── pdfs/    (605 files)                  # official PDFs of active circulars
├── html/        (3,231 files)                # raw HTML of withdrawn circulars
├── processed/
│   ├── markdown/         # clean Markdown from Phase B (source of truth for text)
│   ├── json/             # JSON packets from Phase B (metadata + image/table lists)
│   ├── images/           # saved images, e.g. images/active/13730/*.jpg
│   ├── markdown_enhanced/# Markdown with image-extraction markers added (Phase C)
│   ├── chunks/           # one .jsonl per document: the final chunks (audit copy)
│   └── checkpoints/
│       ├── pipeline_stages.json         # fast resume file
│       ├── embedding_cache.sqlite       # embedding cache (never re-embed unchanged text)
│       └── reports/                     # verification reports (*.md)
└── raw/, manifest/, sample_circulars/, pdfs/, circular_html/   # ingestion working folders
```

### 7.6 `docs/`

| File | Contents |
| :--- | :--- |
| `docs/DATABASE_STORAGE_GUIDE.md` | Plain-language guide to the database: tables, columns, relationships, indexes, queries |
| `docs/database_tables_summary.csv` | One row per table (rows, size, keys) |
| `docs/database_columns.csv` | Every column of every table |
| `docs/database_relationships.csv` | All PK/FK/UNIQUE relationships |
| `docs/database_indexes.csv` | Every index (including HNSW and GIN) |
| `docs/database_document_contents.csv` | Per-circular summary (chunks, images, tables) |
| `docs/database_pipeline_stages.csv` | Per-circular processing stage |
| `docs/RETRIEVAL_GUIDE.md` | Phase D retrieval layer: architecture, commands, config, evaluation, verification snapshot |
| `docs/RETRIEVAL_RULES.md` | Agreed retrieval rules: ACTIVE-only scope, identity checks, fusion/rerank, citation policy, thresholds |

> The CSVs are a **snapshot** (10 Dec 2026). The live database is authoritative;
> the guide states the live numbers.

### 7.7 `src/retrieval/` — Phase D code (local, no API keys)

| File | Responsibility (plain words) |
| :--- | :--- |
| `config.py` | Retrieval settings (env-overridable); search scope is hard-coded `ACTIVE` |
| `identity.py` | Normalises references; classifies ACTIVE vs WITHDRAWN twins; read-only audit |
| `search.py` | Vector search, IDF-weighted full-text search, structured id/reference lookup |
| `reranker.py` | Local cross-encoder wrapper (`BAAI/bge-reranker-base`, CPU) with 0..1 scores |
| `pipeline.py` | `RetrievalEngine`: RRF fusion, diversity, rerank gate, selection, identity verdicts, evidence + context block |
| `evaluation.py` | Loads `evaluation/qa_set.csv`; computes recall@k, MRR, chunk hit, refusal rate; writes MD/CSV reports |

`evaluation/qa_set.csv` (5 starter rows) is the question set for measuring retrieval; the
real 30–50 questions are to be authored by the user. See `docs/RETRIEVAL_GUIDE.md` §7.

---

## 8. The data journey, stage by stage

### 8.1 The storage pipeline in one picture

```mermaid
flowchart LR
    J["JSON packet +<br/>Markdown"] --> L["LOADED"]
    L --> P["PREPROCESSED"]
    P --> C["CHUNKED"]
    C --> E["EMBEDDED"]
    E --> S["STORED"]
    S --> V["VERIFIED"]
    P -. writes .-> EM["markdown_enhanced/<br/>+ image_extractions"]
    C -. writes .-> CH["chunks/*.jsonl<br/>+ circular_chunks"]
    E -. writes .-> VE["circular_chunks.embedding<br/>+ provenance"]
```

Every stage:

1. writes a **RUNNING** row into `pipeline_stage_runs`,
2. does its work,
3. writes **SUCCESS** (or **FAILED**) + duration + inputs/outputs,
4. updates the fast status in `pipeline_stages`.

If a stage is already complete on a re-run, it writes a **SKIPPED** row and
moves on — that is how re-runs take seconds.

### 8.2 Stage 1 — LOADED

| | |
| :--- | :--- |
| **In plain words** | Read the document's description and make sure the circular exists in the database |
| **Input** | `data/processed/json/active/<doc_uid>.json` or `.../withdrawn/<doc_uid>.json` |
| **Code** | `document_loader.py`, `metadata.py`, `orchestrator.py` |
| **What happens** | The packet is loaded; metadata is normalised and validated; if the circular row is missing it is inserted (idempotent) |
| **Output** | One row in `circulars` |
| **Check** | `SELECT doc_uid, title FROM circulars ORDER BY doc_uid;` |

💡 **Why the order matters:** the database enforces that every stage record
belongs to a real circular (a *foreign key*). So the circular row is created
**before** any stage row — this was a real bug that was found and fixed.

### 8.3 Stage 2 — PREPROCESSED

| | |
| :--- | :--- |
| **In plain words** | Tidy the text and read every image |
| **Input** | Markdown + the image list from the JSON packet |
| **Code** | `cleaning.py`, `image_tracking.py` |
| **What happens** | Whitespace/encoding are fixed (meaning untouched). Each image is processed **independently**: try cheap methods in order → optional vision model → context-only fallback. Each attempt is recorded. The enhanced Markdown gets `IMAGE_START … IMAGE_END` markers |
| **Output** | `data/processed/markdown_enhanced/<scope>/<doc_uid>.md` + rows in `image_extractions` |
| **Statuses** | `OK` (faithful extraction), `OFFLINE_ONLY` (description only, not a transcription), `FAILED` |
| **Check** | `SELECT status, method_used, COUNT(*) FROM image_extractions GROUP BY 1,2;` |

**Image method order** (first success wins, configured by `IMAGE_METHODS`):

1. `rapid_latex_ocr` — free local OCR for formulas (if installed)
2. `vlm_gemini` — vision model, **only** if keys are configured and the cheap method failed
3. `context_only` — use the surrounding text; marked `OFFLINE_ONLY` (never pretended to be a transcription)

A per-document cap `IMAGE_MAX_VLM=60` prevents runaway API spend.

### 8.4 Stage 3 — CHUNKED

| | |
| :--- | :--- |
| **In plain words** | Cut the document into ~800-token pieces, with overlap, without breaking tables/formulas/images |
| **Input** | Enhanced Markdown |
| **Code** | `chunking.py` |
| **What happens** | First split into **atomic units**: headings, prose paragraphs, tables, `$$…$$` formulas, image blocks. Greedily pack units up to **800 tokens**. When the next unit would overflow, finish the chunk and start the next with the last **140 tokens** of the previous prose repeated |
| **Tables** | Kept whole. **Only a table bigger than 800 tokens is split**, by data rows, repeating the header in each part (heading says `(table part i/n)`). This prevents the embedding model from truncating a table |
| **Tokenizer** | The **same BGE-M3 tokenizer** as the embedding model, so token counts are exact (not a guess) |
| **Output** | Rows in `circular_chunks` + an audit file `data/processed/chunks/<scope>/<doc_uid>.jsonl` |
| **Per-chunk fields** | `chunk_id`, `doc_uid`, `circular_id`, `lifecycle_status`, `year`, `chunk_index` (1..N, contiguous), `section_heading`, `chunk_type` (`prose`/`table`/`formula`/`mixed`), `token_count`, `char_count`, `chunk_text`, `image_numbers`, `content_sha256` |
| **Check** | `SELECT chunk_type, COUNT(*) FROM circular_chunks GROUP BY 1;` |

**Why overlap?** If a sentence starts at the end of one chunk and finishes at the
start of the next, the reader (and the AI) could lose the meaning. Repeating the
tail keeps the boundary sentence intact in at least one chunk.

### 8.5 Stage 4 — EMBEDDED

| | |
| :--- | :--- |
| **In plain words** | Convert each chunk's text into 1024 numbers that capture its meaning |
| **Input** | Chunk texts (and their `content_sha256`) |
| **Code** | `embeddings.py` |
| **What happens** | The model **BAAI/bge-m3** is loaded once. Before encoding, the cache is checked with the key `model + revision + dim + sha256`. Only new/changed chunks are encoded; they are batched (`EMBED_BATCH_SIZE=16`), L2-normalised, and checked for dimension and finite values. Vectors are written with provenance |
| **Provenance columns** | `embedding_model` = `BAAI/bge-m3`, `embedding_dim` = `1024`, `embedding_revision` = the pinned commit, `embedded_at` = timestamp |
| **Output** | 1024-d vectors in `circular_chunks.embedding` |
| **Check** | `SELECT COUNT(*) FILTER (WHERE embedding IS NULL) FROM circular_chunks;` → should be `0` |
| **Thread safety** | One model process; a lock serialises forward passes so parallel workers never duplicate the 2.2 GB model or race |

**Uniqueness:** because the cache key contains the model + revision + dimension,
vectors from a different model can **never** be mixed with existing ones. The
pipeline refuses to proceed if the model's real dimension differs from
`EMBED_DIM`.

### 8.6 Stage 5 — STORED

| | |
| :--- | :--- |
| **In plain words** | Confirm everything is saved and write the final stage row |
| **Input** | Chunks (already persisted) |
| **What happens** | Records output reference `circular_chunks` and the record count so storage is explicit and auditable |
| **Output** | `pipeline_stages.stage = 'STORED'` |

### 8.7 Stage 6 — VERIFIED

| | |
| :--- | :--- |
| **In plain words** | Ask the database 15 "quality" questions; only a full pass counts |
| **Code** | `verification.py` |
| **What happens** | Runs the 15 checks (section 12), writes a Markdown report, and marks documents `VERIFIED` **only if their processing succeeded** |
| **Output** | `data/processed/checkpoints/reports/storage_verification_<timestamp>.md` and `pipeline_stages.stage = 'VERIFIED'` |

### 8.8 How resume (skip already-done work) works

Resume is decided by **artifacts**, not by a label, which makes it robust:

| Stage | Skipped when… |
| :--- | :--- |
| PREPROCESSED | The enhanced Markdown file exists and is non-empty |
| CHUNKED | The chunk file exists and is non-empty |
| EMBEDDED | The database already holds **at least as many vectors as chunks** |
| LOADED | The circular row exists |

Extra safety:

- A stage is never allowed to move **backwards** (a re-run cannot downgrade `VERIFIED`).
- `RUNNING` rows left by a crashed run are marked `ABANDONED` at the next start.
- One bad document never stops the others.

---

## 9. How to run everything (commands in order)

Run everything from `cd D:\rbi-circulars-chatbot`.

### Step 0 — Make sure the database is running

```powershell
docker start rbi-pgvector
docker ps --filter name=rbi-pgvector
```

💡 If `rbi-pgvector` already shows "Up", you're ready.

### Step 1 (optional) — Ingest raw circulars (Phase A)

Only needed if you want fresh circulars. The corpus is already downloaded.

```powershell
# A quick test on 5 circulars
.\venv\Scripts\python.exe ingest_notifications.py --limit 5

# Full 2025–2026 active circulars
.\venv\Scripts\python.exe ingest_notifications.py --years 2025,2026 --workers 2 --delay 0.3
```

**What this means:** visits each circular page, proves it is a human-like session
to get past RBI's anti-bot protection, saves the HTML and the official PDF, and
records metadata in the SQLite catalog. Already-downloaded items are skipped.

**Phase A in detail (what the ingestion scripts do)**

| Aspect | Detail |
| :--- | :--- |
| **Dual preservation** | For every active circular the system keeps **both** the pure HTML body (website boilerplate removed) **and** the official binary PDF |
| **Text extraction** | Text is extracted from HTML and from PDF (`pymupdf`) and stored in the SQLite catalog for search |
| **Anti-bot (WAF) handling** | RBI's PDF host serves a small security-challenge page to bots. The scripts first visit the circular's web page to collect the session cookies (`TS0178b498`, `ASP.NET_SessionId`, `ASLBSA`), then request the PDF with the same session, a `Referer` header, and `Accept: application/pdf`, and finally verify the file starts with `%PDF` before saving |
| **Catalog database** | `data/rbi_withdrawn_circulars.db` (SQLite) with tables `active_notifications` (active 2025–2026) and `withdrawn_circulars` (historical archive) |
| **CSV / JSON exports** | `data/active_notifications.csv/.json`, `data/all_withdrawn_circulars.csv/.json`, plus per-department CSVs (`rra_2_0…`, `regulation…`, `supervision…`) |
| **Checkpointing** | Each script records progress, so re-running skips what is already downloaded (fast, idempotent) |
| **Where files land** | `data/notifications/html/` and `data/notifications/pdfs/` (active); `data/html/` (withdrawn) |

### Step 2 — Preprocess (Phase B)

Turns HTML/PDF into clean Markdown + a JSON packet, extracting images and tables
and loading the document + images + tables into PostgreSQL.

```powershell
# Recommended first: a curated 5-circular suite covering tricky cases
.\venv\Scripts\python.exe run_preprocessing.py --sample-suite

# Then all active circulars, loading into PostgreSQL
.\venv\Scripts\python.exe run_preprocessing.py --all --scope active --load-pg
```

**Useful options**

| Option | Meaning |
| :--- | :--- |
| `--scope active` / `withdrawn` / `both` | Which lifecycle group |
| `--years 2025,2026` | Which years |
| `--limit N` | Only the first N |
| `--uids active_13744,...` | Exact documents |
| `--force` | Re-do even if checkpointed |
| `--load-pg` | Push into PostgreSQL |
| `--html-only-no-pdf-enclosure` | Do not append the PDF covering-letter body |

🕐 12 documents ≈ 1–3 minutes (no AI used).

### Step 3 — Storage pipeline: validate on 10 first (Phase C) ⭐

```powershell
.\venv\Scripts\python.exe run_pipeline.py --limit 10 --rechunk --workers 4
```

**What this means**

| Flag | Meaning |
| :--- | :--- |
| `--limit 10` | Choose 10 circulars (deterministic order) |
| `--rechunk` | Re-cut and re-embed (keeps the existing image preprocessing) |
| `--workers 4` | Process up to 4 documents at once |

🕐 The first run also **downloads BGE-M3 (~2.2 GB)**; then a 10-document batch
takes about **10 minutes** on CPU. ✅ Expect a final line:
`Overall verification: PASS`.

> ⚠ The first run needs internet (once) for the model. All later runs use the
> local cache and need no internet.

### Step 4 — Storage pipeline: run everything

```powershell
.\venv\Scripts\python.exe run_pipeline.py --all --workers 4
```

**What this means:** process **every** discoverable circular in the active scope.
Already-done stages are skipped (seconds), so only genuinely new documents cost
time.

🕐 The largest master circular (`active_12815`, 257 chunks) took ~24 minutes on
CPU; a typical circular takes 1–3 minutes.

### Step 5 — Re-verify anytime (no processing, seconds)

```powershell
.\venv\Scripts\python.exe run_pipeline.py --all --verify-only
```

### Step 6 — Other useful pipeline commands

```powershell
# Re-embed only, keeping existing chunks
.\venv\Scripts\python.exe run_pipeline.py --limit 10 --reembed --workers 4

# Specific circulars by RBI id, forcing a re-chunk
.\venv\Scripts\python.exe run_pipeline.py --circular-ids 13744,13743 --rechunk

# Include withdrawn circulars too
.\venv\Scripts\python.exe run_pipeline.py --scope both --all --workers 4

# Force everything to be redone (rarely needed)
.\venv\Scripts\python.exe run_pipeline.py --all --force --workers 4
```

### Step 7 — Retrieval layer (Phase D, local models, no API keys)

```powershell
# Ask a question -> ranked ACTIVE-only evidence with citations
.\venv\Scripts\python.exe run_retrieval.py ask "What are the LCR requirements for scheduled commercial banks?"

# JSON output / no reranker / explicit circular id
.\venv\Scripts\python.exe run_retrieval.py ask "..." --json
.\venv\Scripts\python.exe run_retrieval.py ask "..." --no-rerank
.\venv\Scripts\python.exe run_retrieval.py ask "What does circular 12836 say?"

# Read-only ACTIVE/WITHDRAWN identity audit
.\venv\Scripts\python.exe run_retrieval.py audit-identity --save

# Evaluate on the question set (after 30-50 questions are authored)
.\venv\Scripts\python.exe run_retrieval.py evaluate --qa evaluation/qa_set.csv --top-k 5
```

🕐 First query in a CLI process is ~40–60 s on CPU (loads BGE-M3 and the reranker);
warm reranked queries are ~7–9 s. No API keys or network are used. Full details:
[`docs/RETRIEVAL_GUIDE.md`](docs/RETRIEVAL_GUIDE.md) and
[`docs/RETRIEVAL_RULES.md`](docs/RETRIEVAL_RULES.md).

### The "last 20 minutes" full run (copy-paste)

```powershell
cd D:\rbi-circulars-chatbot
docker start rbi-pgvector
.\venv\Scripts\python.exe run_pipeline.py --all --workers 4
.\venv\Scripts\python.exe run_pipeline.py --all --verify-only
```

> 💡 `run_pipeline.py` exits with status `0` on PASS. In PowerShell you may still
> see a red `NativeCommandError` block when the model prints a progress bar to
> the error stream — that is cosmetic; check the `Overall verification:` line.

---

## 10. How data is stored (files + database)

### 10.1 Two layers, on purpose

| Layer | Where | Why |
| :--- | :--- | :--- |
| **Files** | `data/processed/…` | Human-readable copies, easy backup, easy to eyeball |
| **Database** | PostgreSQL `rbi_circulars` in Docker | The queryable **source of truth**, including the numeric vectors |

> **Rule of thumb:** the database is the truth; the files are readable copies.

### 10.2 The 8 database tables (and 2 views)

| # | Table | What it holds | Key | Links to |
| :--- | :--- | :--- | :--- | :--- |
| 1 | `circulars` | One row per circular: all metadata + the full clean text | `doc_uid` | — |
| 2 | `circular_images` | Original image records (path, size, context, anchor) | `image_id` | `doc_uid → circulars` |
| 3 | `circular_tables` | Extracted tables (Markdown/HTML/JSON) | `table_id` | `doc_uid → circulars` |
| 4 | `image_extractions` | Per-image tracking: boundaries, method, status, extracted text | `extraction_id` | `doc_uid → circulars` |
| 5 | `circular_chunks` | **The searchable pieces:** text + metadata + `embedding vector(1024)` + keyword index | `chunk_id` | `doc_uid → circulars` |
| 6 | `pipeline_stages` | Latest stage + counts per circular (fast status) | `doc_uid` | `doc_uid → circulars` |
| 7 | `pipeline_stage_runs` | **Every** stage attempt: status, timing, inputs/outputs, errors | `run_id` | `doc_uid → circulars` |
| 8 | `preprocessing_checkpoints` | Phase-B resume state | `doc_uid` | `doc_uid → circulars` |

**Plus 2 views** (saved queries, no data of their own):

| View | Shows |
| :--- | :--- |
| `active_notifications_preprocessed` | Rows of `circulars` where status = ACTIVE (12 rows now) |
| `withdrawn_circulars_preprocessed` | Rows where status = WITHDRAWN (0 rows now) |

**Plus 2 extensions:** `plpgsql` (standard) and `vector` (the pgvector add-on).

### 10.3 Relationships (the family tree)

```mermaid
erDiagram
    circulars ||--o{ circular_images : "has"
    circulars ||--o{ circular_tables : "has"
    circulars ||--o{ image_extractions : "has"
    circulars ||--o{ circular_chunks : "has"
    circulars ||--|| pipeline_stages : "about"
    circulars ||--o{ pipeline_stage_runs : "history"
    circulars ||--|| preprocessing_checkpoints : "resume"
```

In words:

```
circulars (1 row per circular)
  ├── many circular_images         (photos/figures found)
  ├── many circular_tables         (tables found)
  ├── many image_extractions       (how each image was read)
  ├── many circular_chunks         ★ the chunks that will be searched
  ├── one  pipeline_stages         (current status)
  ├── many pipeline_stage_runs     (audit history of every attempt)
  └── one  preprocessing_checkpoints (Phase-B resume state)
```

Deleting a circular automatically deletes all of its children (`ON DELETE CASCADE`).

### 10.4 The most important table: `circular_chunks`

| Column | Type | Plain meaning |
| :--- | :--- | :--- |
| `chunk_id` | text (PK) | Unique chunk name, e.g. `active_13730_chunk_0010` |
| `doc_uid` | text (FK) | Which circular it belongs to |
| `chunk_index` | integer | Position 1..N (unique per document) |
| `section_heading` | text | Nearest heading above the chunk |
| `chunk_type` | text | `prose` / `table` / `formula` / `mixed` |
| `token_count` / `char_count` | integer | Size |
| `chunk_text` | text | The actual words |
| `image_numbers` | jsonb | Which images the chunk references |
| `content_sha256` | text | Fingerprint of the text (used by the cache) |
| `embedding` | vector(1024) | **The meaning**, 1024 numbers, HNSW-indexed |
| `embedding_model` | text | `BAAI/bge-m3` |
| `embedding_dim` | integer | `1024` |
| `embedding_revision` | text | Pinned model commit (reproducibility) |
| `embedded_at` | timestamptz | When the vector was written |
| `tsv` | tsvector | **Generated** keyword index (full-text search) |
| `created_at` | timestamptz | When the row was written |

**Indexes on this table:** `doc_uid`, `circular_id`, `lifecycle_status`,
`embedding_model`, a **GIN** index on `tsv` (keyword search), and an **HNSW**
index on `embedding` (similarity search).

### 10.5 A concrete example row (abridged)

| Field | Value |
| :--- | :--- |
| `chunk_id` | `active_13743_chunk_0007` |
| `doc_uid` | `active_13743` |
| `chunk_index` | 7 |
| `section_heading` | "Reserve Bank of India (Commercial Banks…)" |
| `chunk_type` | `prose` |
| `token_count` | 894 |
| `chunk_text` | "…the bank shall maintain…" |
| `embedding` | `[0.0134, -0.2210, 0.0871, … 1024 numbers …]` |
| `embedding_model` | `BAAI/bge-m3` |
| `embedding_dim` | `1024` |
| `embedding_revision` | `5617a9f61b028005a4858fdac845db406aefb181` |

### 10.6 The stage ledger: `pipeline_stage_runs`

This is the audit trail. For every stage attempt it records:
`stage` (LOADED…STORED), `status` (RUNNING/SUCCESS/FAILED/SKIPPED/ABANDONED),
`started_at`, `finished_at`, `duration_ms`, `input_ref`, `output_ref`,
`records_in`, `records_out`, `error_message`, and a `details` JSONB blob
(model, tokenizer, image counts…).

- `pipeline_stages` answers: *"Where is this circular now?"*
- `pipeline_stage_runs` answers: *"What happened, when, how long did it take, and why did it fail?"*

---

## 11. Inspect the data yourself

### 11.1 Look at the files

```powershell
# A chunk file (one JSON object per line)
Get-Content data\processed\chunks\active\active_13730.jsonl -TotalCount 1

# The enhanced Markdown (with image markers)
Get-Content data\processed\markdown_enhanced\active\active_13730.md -TotalCount 40

# The latest verification report
Get-ChildItem data\processed\checkpoints\reports\storage_verification_*.md |
  Sort-Object LastWriteTime -Descending | Select-Object -First 1
```

### 11.2 Open a SQL shell

```powershell
docker exec -it rbi-pgvector psql -U postgres -d rbi_circulars
```

Useful commands inside `psql`:

```sql
\dt                       -- list tables
\dv                       -- list views
\d circular_chunks        -- describe a table
\q                        -- quit
```

### 11.3 Copy-paste SQL cookbook

Run these with:

```powershell
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "<SQL>"
```

**How many documents / chunks / vectors?**

```sql
SELECT
  (SELECT COUNT(*) FROM circulars)        AS circulars,
  (SELECT COUNT(*) FROM circular_chunks)  AS chunks,
  (SELECT COUNT(*) FROM circular_chunks WHERE embedding IS NOT NULL) AS embedded;
```

**Where is each circular now?**

```sql
SELECT doc_uid, stage, chunk_count, embedding_count, error_message
FROM pipeline_stages ORDER BY doc_uid;
```

**Chunk size spread**

```sql
SELECT MIN(token_count), ROUND(AVG(token_count)), MAX(token_count),
       COUNT(*) FILTER (WHERE token_count BETWEEN 512 AND 1024) AS in_band
FROM circular_chunks;
```

**Show the first 200 characters of 5 chunks**

```sql
SELECT chunk_id, token_count, LEFT(chunk_text, 200)
FROM circular_chunks ORDER BY chunk_id LIMIT 5;
```

**Keyword search (full-text)**

```sql
SELECT chunk_id, LEFT(chunk_text, 120)
FROM circular_chunks
WHERE tsv @@ plainto_tsquery('english', 'securitisation credit protection')
LIMIT 5;
```

**Meaning search (vector/cosine)** — replaces the query with a *word* version
only for illustration; the real app embeds the question with BGE-M3 first:

```sql
SELECT chunk_id, LEFT(chunk_text, 100) AS preview,
       1 - (embedding <=> (SELECT embedding
                           FROM circular_chunks
                           WHERE embedding IS NOT NULL LIMIT 1)) AS similarity
FROM circular_chunks
WHERE embedding IS NOT NULL
ORDER BY embedding <=> (SELECT embedding
                        FROM circular_chunks
                        WHERE embedding IS NOT NULL LIMIT 1)
LIMIT 5;
```

**Stage timing (how long each stage takes)**

```sql
SELECT stage, status, COUNT(*), ROUND(AVG(duration_ms)) AS avg_ms
FROM pipeline_stage_runs
GROUP BY stage, status ORDER BY stage, status;
```

**Image status**

```sql
SELECT status, method_used, COUNT(*) FROM image_extractions GROUP BY 1,2;
```

### 11.4 A quick Python check (no SQL shell needed)

```powershell
.\venv\Scripts\python.exe -c "import psycopg2, os; from dotenv import load_dotenv; load_dotenv(); c=psycopg2.connect(host=os.getenv('PGHOST'), port=os.getenv('PGPORT'), dbname=os.getenv('PGDATABASE'), user=os.getenv('PGUSER'), password=os.getenv('PGPASSWORD')); cur=c.cursor(); cur.execute('SELECT COUNT(*), COUNT(embedding) FROM circular_chunks'); print(cur.fetchone()); c.close()"
```

Expected: `(465, 465)`.

---

## 12. Verification — what "PASS" means

`verification.py` runs **15 checks** against the selected documents. Only if all
pass does the run report `PASS`.

| # | Check | Question it answers (plain words) |
| :--- | :--- | :--- |
| 1 | `documents_present` | Did every chosen circular actually arrive in the database? |
| 2 | `no_orphan_chunks` | Is any chunk attached to a missing circular? |
| 3 | `no_empty_chunks` | Is any chunk blank? |
| 4 | `unique_chunk_indices` | Does any `(document, index)` repeat? |
| 5 | `contiguous_chunk_indices` | Do indices run 1..N without gaps? |
| 6 | `chunk_metadata_present` | Does every chunk have a status and heading? |
| 7 | `embeddings_present` | Does every chunk have a vector? |
| 8 | `embedding_dim_consistent` | Is every vector exactly 1024-d? |
| 9 | `embedding_model_consistent` | Did every vector come from BGE-M3? |
| 10 | `embedding_provenance_dim` | Does the stored dimension column match? |
| 11 | `embedding_revision_recorded` | Is the model revision stored (for reproducibility)? |
| 12 | `embeddings_normalized` | Are vectors unit-length (cosine = dot product)? |
| 13 | `image_boundaries_present` | Do all images have start/end boundaries? |
| 14 | `stage_counts_match` | Do the stage counters match the real row counts? |
| 15 | `retrievable_by_circular_id` | Can chunks be joined back to a real RBI circular id? |

A report is written to
`data/processed/checkpoints/reports/storage_verification_<timestamp>.md`, e.g.:

```
# Storage Verification Report
- Documents in run: 12
- Embedding model: BAAI/bge-m3 (1024-d, local)
- Total chunks: 465
- Embedded chunks: 465
- Failed images: 0
- Overall: PASS
```

---

## 13. Configuration reference (.env)

All settings live in `.env` at the project root and are read by
`src/preprocessing/config.py`, `src/pipeline/config.py` and
`src/retrieval/config.py`. Defaults in the code match the values below.

### PostgreSQL

| Variable | Example | Meaning |
| :--- | :--- | :--- |
| `PGHOST` | `localhost` | Database server address |
| `PGPORT` | `5433` | **Docker** port (container's 5432 is mapped here) |
| `PGDATABASE` | `rbi_circulars` | Database name |
| `PGUSER` | `postgres` | Database user |
| `PGPASSWORD` | `rbi_local_pass` | Local dev password (change for anything real) |
| `DATABASE_URL` | *(optional)* | A single connection URL that overrides the fields above |

### Embeddings (local, free)

| Variable | Value | Meaning |
| :--- | :--- | :--- |
| `EMBED_PROVIDER` | `local` | Use the local model; never an API for embeddings |
| `EMBEDDING_MODEL` | `BAAI/bge-m3` | Multilingual model (1024-d, 8192-token context, MIT) |
| `EMBEDDING_REVISION` | `5617a9f6…b181` | Pinned commit for reproducibility |
| `EMBED_DIM` | `1024` | Must match the model output |
| `EMBED_DEVICE` | `cpu` | `cuda` only if you have a modern driver |
| `EMBED_BATCH_SIZE` | `16` | Texts per forward pass |
| `EMBED_NORMALIZE` | `1` | L2-normalise vectors (cosine = dot product) |
| `EMBED_MAX_SEQ_LENGTH` | `1024` | Max tokens per text |
| `EMBED_CACHE_PATH` | *(optional)* | SQLite cache path; defaults under `data/processed/checkpoints/` |

### Chunking

| Variable | Value | Meaning |
| :--- | :--- | :--- |
| `CHUNK_MAX_TOKENS` | `800` | Target chunk size |
| `CHUNK_OVERLAP_TOKENS` | `140` | Overlap (~17.5%) |
| `CHUNK_MIN_TOKENS` | `40` | Drop tiny trailing prose |
| `TOKENIZER_NAME` | `BAAI/bge-m3` | Exact tokenizer for counting and overlap |
| `TOKENIZER_REVISION` | `5617a9f6…b181` | Pinned tokenizer revision |

### Images (optional vision fallback)

| Variable | Value | Meaning |
| :--- | :--- | :--- |
| `IMAGE_METHODS` | `rapid_latex_ocr,vlm_gemini,context_only` | Order of methods tried per image |
| `IMAGE_MAX_VLM` | `60` | Max vision calls per document |
| `GEMINI_VLM_MODEL` | `gemini-2.5-flash` | Vision model (only used if keys exist) |
| `GEMINI_KEYS` | *(optional)* | Comma-separated Gemini keys |
| `API_KEYS` | *(optional)* | Comma-separated OpenRouter keys |

### Retrieval (Phase D - all optional; scope is always ACTIVE)

| Variable | Default | Meaning |
| :--- | :--- | :--- |
| `RETRIEVAL_VECTOR_K` / `RETRIEVAL_FTS_K` | `50` / `50` | Candidates per search branch |
| `RETRIEVAL_RRF_K` | `60` | Reciprocal Rank Fusion constant |
| `RETRIEVAL_RERANK` | `1` | Enable the local cross-encoder reranker |
| `RETRIEVAL_RERANK_MODEL` | `BAAI/bge-reranker-base` | Local reranker model (HF cache) |
| `RETRIEVAL_RERANK_CANDIDATES` | `12` | Fused candidates sent to the reranker (max 3/circular) |
| `RETRIEVAL_RERANK_MAX_CHARS` | `1000` | Text prefix per candidate for the reranker |
| `RETRIEVAL_FINAL_K` | `6` | Evidence chunks returned |
| `RETRIEVAL_MAX_PER_CIRCULAR` | `2` | Max chunks from one circular in evidence |
| `RETRIEVAL_MIN_RERANK_SCORE` | `0.10` | Provisional relevance gate (calibrate on QA set) |
| `RETRIEVAL_STRONG_RERANK_SCORE` | `0.50` | "strong" label threshold |

See [`docs/RETRIEVAL_GUIDE.md`](docs/RETRIEVAL_GUIDE.md) §6 for the full list.

Fine print on embeddings vs images:

- **Embeddings:** always local, always free, never need a key.
- **Images:** cheap local method first; the vision model is only a fallback and
  only runs if you set keys. `context_only` never claims to be a transcription.

---

## 14. Current verified state of the project

Measured from the live database on **20 Dec 2026** (supersedes the 15 Dec 12-document milestone).

| Metric | Value |
| :--- | :--- |
| Documents in database | **689** — 605 ACTIVE, 84 WITHDRAWN |
| Chunks in database | **3,510** — 2,744 ACTIVE, 766 WITHDRAWN |
| Chunks embedded | **3,510 / 3,510 (100%)**; 0 missing, 0 oversized |
| Embedding model / dimension / revision | `BAAI/bge-m3` / **1024** / `5617a9f61b028005a4858fdac845db406aefb181` |
| Vectors from another model | **0** |
| Max chunk tokens | **987** (ACTIVE 987, WITHDRAWN 941) |
| Average chunk tokens | ACTIVE 771, WITHDRAWN 804 |
| Chunks in the 512–1024 band | **3,139 / 3,510 (89.4%)** |
| Chunk types | prose 2,802 · mixed 430 · table 278 |
| Database size on disk | ~**92 MB** |
| Chunk vs document status mismatches | **0** |
| Identity audit (ACTIVE vs WITHDRAWN twins) | **PASS** — 61 same-`circular_id` pairs, all `same_circular`; 0 cross-id reference matches; 1 WITHDRAWN doc with NULL `circular_id` (`withdrawn_supervision_1`) |
| Retrieval smoke checks | ACTIVE-only evidence enforced on 6 queries; structured ID/reference lookup verified; see [`docs/RETRIEVAL_GUIDE.md`](docs/RETRIEVAL_GUIDE.md) §8 |
| Evaluation set | 5 starter/control rows in `evaluation/qa_set.csv`; real 30–50 questions to be authored by the user |

**Collections**

| Collection | Docs | Chunks | Embedded | Chunk status |
| :--- | ---: | ---: | ---: | :--- |
| ACTIVE | 605 | 2,744 | 2,744 | searchable by retrieval |
| WITHDRAWN | 84 | 766 | 766 | stored unchanged, never returned |

**Parked items (deliberately not changed):** 61 ACTIVE/WITHDRAWN twin pairs,
leftover files for 5 previously deleted docs, duplicate rows in
`data/all_withdrawn_circulars.json`, full withdrawn catalogue (~10,800 entries) not
ingested, deferred manual content sign-off, and duplicate-row cleanup in both
collections. Retrieval stays correct without touching them (ACTIVE-only scope +
max 2 chunks per circular).

---

## 15. Troubleshooting

| Symptom | Likely cause | Fix |
| :--- | :--- | :--- |
| `error during connect` from Docker | Docker Desktop not running | Start Docker Desktop; wait for the whale icon |
| `psycopg2.OperationalError` | Database container stopped or wrong port | `docker start rbi-pgvector`; confirm `PGPORT=5433` |
| `port is already allocated` | Something else uses 5433 | Stop that program, or map a different host port |
| `No module named torch` | Packages not installed in `venv` | Re-run the pip installs (step 5.3) |
| `Embedding dimension mismatch` | `EMBED_DIM` ≠ model output | Set `EMBED_DIM=1024` for BGE-M3 |
| `column "embedding_model" does not exist` | Old schema | Any run auto-migrates via `ensure_schema()` |
| Model download hangs | First run needs internet | Wait, or pre-download BGE-M3 into the HF cache |
| `vector_norm() unavailable` | Older pgvector | Check is skipped safely; upgrade pgvector |
| Verification fails `embeddings_present` | A migration cleared vectors | Run with `--reembed` |
| `pipeline_stage_runs_doc_uid_fkey` violation | A brand-new document selected before its `circulars` row existed | Fixed: the document row is now inserted before the LOADED stage |
| Red `NativeCommandError` but `Overall verification: PASS` | The model prints a progress bar to the error stream | Cosmetic — trust the PASS line and exit code 0 |
| Ctrl+C in the middle | Interrupted run | Just run the same command again; artifacts resume and stale `RUNNING` rows become `ABANDONED` |

**Useful logs**

```powershell
Get-Content logs\pipeline.log -Tail 40
Get-Content logs\preprocessing.log -Tail 40
```

---

## 16. Cost and performance

| Operation | Cost |
| :--- | :--- |
| Ingestion (download HTML/PDF) | ₹0 (just bandwidth) |
| Text cleaning / chunking | ₹0 (local code) |
| **BGE-M3 embeddings** | **₹0** (local model) |
| Vector storage / search | ₹0 (local PostgreSQL) |
| Local OCR for formulas | ₹0 when `rapid_latex_ocr` is installed |
| Vision model on hard images | Only if cheap methods fail **and** you configured keys |

Measured stage cost (from the ledger during the 12-document validation milestone; `SUCCESS` rows only):

| Stage | Attempts | Average | Maximum | Total |
| :--- | ---: | ---: | ---: | ---: |
| `LOADED` | 49 | 12 ms | 21 ms | 0.6 s |
| `PREPROCESSED` | 5 | 306 ms | 370 ms | 1.5 s |
| `CHUNKED` | 17 | 501 ms | 2.8 s | 8.5 s |
| `EMBEDDED` | 13 | **274 s** | **1,424 s** | **3,564 s** |
| `STORED` | 45 | 11 ms | 111 ms | 0.5 s |

**Retrieval latency (20 Dec 2026, CPU, corpus 2,744 ACTIVE chunks)**

| Step | Observed |
| :--- | :--- |
| Query embedding (cold, first call in process) | ~25–30 s (includes BGE-M3 model load) |
| Query embedding (warm) | ~0.28 s |
| Vector search top 50 (exact scan at current size) | ~60–100 ms |
| Full-text search + RRF | ~120–180 ms combined with vector search |
| Rerank 12 candidates (cold model load) | ~8–15 s load + ~7–15 s scoring |
| Whole first query | ~40–60 s |
| Whole warm query | ~7–9 s (rerank dominates) |
| Cost | ₹0 — local models, no API keys |

**Embedding is ~99.7% of storage compute.** Everything else is effectively free.
This is why:

- the embedding cache matters (unchanged text is never re-embedded),
- the structural work runs with several workers while the model stays single-process.

**To go faster:** install a newer NVIDIA driver so PyTorch can use the GPU
(`EMBED_DEVICE=cuda`), or run on a machine with a supported GPU. The `451.67`
driver on this PC is too old for current CUDA builds, hence CPU.

---

## 17. What comes next (the chat / answer layer)

The retrieval layer (Phase D search) is now built — see
[`docs/RETRIEVAL_GUIDE.md`](docs/RETRIEVAL_GUIDE.md). Given a question it:

1. embeds the question with the **same local BGE-M3 model** (provenance-checked),
2. runs vector search over **ACTIVE circulars only** with an exact scan at the current
   2,744-chunk size (the HNSW index stays for growth) — top 50,
3. combines it with PostgreSQL full-text search (`tsv`, IDF-weighted distinctive lexemes)
   and deterministic lookup for quoted `circular_id` / RBI references,
4. fuses the lists with Reciprocal Rank Fusion (k=60, structured boost),
5. reranks the top 12 candidates (max 3 per circular) with the local
   `BAAI/bge-reranker-base` cross-encoder, keeping exact ID matches exempt from the gate,
6. drops adjacent/duplicate chunks, caps 2 chunks per circular, validates ACTIVE vs
   WITHDRAWN identity, and returns up to 6 citable evidence chunks (`format_context`).
7. uses **no API keys** and never modifies the database.

**Still to do for the chatbot**

- **Author the evaluation question set** (`evaluation/qa_set.csv`): 30–50 real questions,
  including 5–10 unanswerable controls; then run `run_retrieval.py evaluate` with and
  without `--no-rerank` and calibrate the provisional relevance gate (default 0.10).
- **Answer-generation layer:** send `format_context(result)` to an LLM (local no-key LLM
  or a deliberately chosen API key), require citations to `chunk_id` / `circular_id`, and
  refuse when evidence is weak or absent.
- **Parked data items remain untouched:** catalogue duplicates, the 61 ACTIVE/WITHDRAWN
  twins, leftover files for 5 deleted docs, duplicate withdrawn-catalogue rows, and manual
  content sign-off. Retrieval handles them correctly without deleting anything.

---

## 18. Glossary

| Term | Meaning |
| :--- | :--- |
| **BGE-M3** | Open-source multilingual embedding model used here (1024-d, MIT). |
| **ACTIVE / WITHDRAWN** | Lifecycle status of a circular; retrieval only ever returns ACTIVE content. |
| **Chunk** | A ~800-token slice of a document that is stored and searched. |
| **Citation** | The source identifiers attached to evidence: `circular_id`, reference no., headline, `chunk_id`. |
| **Cosine similarity** | 0–1 measure of how alike two vectors are. |
| **Cross-encoder (reranker)** | Local model that scores a (question, chunk) pair directly to refine the ranking. |
| **RRF (Reciprocal Rank Fusion)** | Combining several ranked lists by summing `1 / (k + rank)`; avoids comparing incompatible scores. |
| **Docker** | Runs software in a self-contained box (container). |
| **Embedding** | 1024 numbers representing the meaning of text. |
| **HNSW** | Fast "nearest vector" search index. |
| **Idempotent** | Safe to run twice; no duplicates. |
| **Overlap** | Repeated tail tokens between chunks. |
| **pgvector** | PostgreSQL add-on for storing/searching vectors. |
| **Provenance** | Record of which model/revision/dimension produced a vector. |
| **SHA-256** | Text fingerprint used for change detection and caching. |
| **Token** | Sub-word unit AI models count. |
| **Volume (Docker)** | Permanent disk area that survives container restarts. |
| **VLM** | Vision-language model that reads images (optional here). |

---

## 19. Other documents in this repo

| File | What it covers |
| :--- | :--- |
| `README.md` | Phase A ingestion overview (downloads, WAF handling, catalogs) |
| `README_NOTIFICATIONS_INGESTION.md` | Detailed ingestion manual for active circulars |
| `README_PREPROCESSING.md` | Phase B preprocessing overview |
| `IMPLEMENTATION_PLAN_RAW_INGESTION.md` | Architecture of the ingestion phase |
| `PREPROCESSING_ARCHITECTURE_AND_RESEARCH.md` | Preprocessing research/design notes |
| `preprocess-storage.md` | Preprocessing + storage walkthrough |
| `imp-15-12.md` | **Implementation notes for the storage pipeline (Phase C) + Phase D retrieval notes** |
| `docs/DATABASE_STORAGE_GUIDE.md` | Database-only deep dive (tables, columns, indexes, queries) |
| `docs/RETRIEVAL_GUIDE.md` | **Retrieval layer guide (Phase D)** — architecture, commands, config, evaluation, verification snapshot |
| `docs/RETRIEVAL_RULES.md` | **Retrieval rules** — ACTIVE-only scope, identity validation, fusion/rerank, citation policy, thresholds |
| `evaluation/qa_set.csv` | Evaluation questions (starter rows; user authors 30–50) |
| `PROJECT_ISSUES_FINDINGS_LOG.md` | Log of problems found and resolved |
| **`SETUP_GUIDE.md`** | **This file — start here** |
