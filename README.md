# RBI Circulars Chatbot — Complete Project Guide

> **Version:** 22 December 2026  
> **What is implemented today:** raw ingestion → modular preprocessing → token chunking → local BGE-M3 embeddings → PostgreSQL/pgvector storage → hybrid retrieval + local reranking → grounded answer generation (Gemini or local Ollama) → ChatGPT-style web UI with DB persistence.

This README is written for **everyone** — technical and non-technical readers. It explains what each part does, why it exists, how it works, how to install and run the project step by step, how to verify each result, and where everything is saved.

---

## Table of Contents

1. [What this project does (in plain words)](#1-what-this-project-does-in-plain-words)
2. [The full pipeline at a glance](#2-the-full-pipeline-at-a-glance)
3. [Important terms explained simply](#3-important-terms-explained-simply)
4. [Current project status snapshot](#4-current-project-status-snapshot)
5. [Project files and folders](#5-project-files-and-folders)
6. [Prerequisites](#6-prerequisites)
7. [Step-by-step setup](#7-step-by-step-setup)
8. [Stage 1 — Raw ingestion and archiving](#8-stage-1--raw-ingestion-and-archiving)
9. [Stage 2 — Modular preprocessing](#9-stage-2--modular-preprocessing)
10. [Stage 3 — Chunking, embedding and storage](#10-stage-3--chunking-embedding-and-storage)
11. [Stage 4 — Retrieval and reranking](#11-stage-4--retrieval-and-reranking)
12. [Stage 5 — Batch answer generation](#12-stage-5--batch-answer-generation)
13. [Stage 6 — ChatGPT-style UI](#13-stage-6--chatgpt-style-ui)
14. [Database schema and relationships](#14-database-schema-and-relationships)
15. [Configuration reference (`.env`)](#15-configuration-reference-env)
16. [Commands cheat sheet](#16-commands-cheat-sheet)
17. [Verification and cross-check playbook](#17-verification-and-cross-check-playbook)
18. [Troubleshooting](#18-troubleshooting)
19. [Design principles and scope boundaries](#19-design-principles-and-scope-boundaries)
20. [Related documents](#20-related-documents)

---

## 1. What this project does (in plain words)

The Reserve Bank of India (RBI) publishes circulars, notifications and master directions on its website, usually as both a web page (HTML) and a PDF. These documents are long, use complex tables, contain images and formulas, and are written in formal regulatory language.

This project builds a **question-answering assistant** over those circulars. You ask a question in plain English, such as:

> "What does circular 12776 say?"

The system does six things:

1. **Download and preserve** the original RBI documents (HTML and PDF) exactly as published.
2. **Clean and structure** the content: remove website clutter, extract text, tables and images, and save readable Markdown and JSON files.
3. **Split the text into chunks** of about 800 tokens and convert every chunk into a numeric "meaning vector" (embedding) using the free, local `BAAI/bge-m3` model.
4. **Store everything** in PostgreSQL with the `pgvector` extension so it can be searched both by meaning and by keywords.
5. **Find the best evidence** for a question using hybrid search, then rerank the candidates with a local cross-encoder model.
6. **Generate a grounded answer** (using Gemini API or a local Ollama model) that cites the exact circular and chunk, and **show it in a ChatGPT-style web UI**, saving every conversation and answer in the database.

The most important safety rule: **the assistant answers only from ACTIVE RBI circulars** found in the database. It never answers from withdrawn circulars and refuses to guess when the evidence is weak or absent.

---

## 2. The full pipeline at a glance

```
┌─────────────────────────────────────────────────────────────────────────┐
│ STAGE 1 — RAW INGESTION (RBI website → local raw archive)              │
│                                                                         │
│ Active notifications:  ingest_notifications.py                          │
│ Withdrawn circulars:   extract_withdrawn_circulars.py                   │
│                        + scrape_circular_details.py                     │
│                        + download_all_contents.py                       │
│                                                                         │
│ Output: raw HTML, PDFs, SQLite database, CSV/JSON catalogues           │
└───────────────────────────────────┬─────────────────────────────────────┘
                                    ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ STAGE 2 — MODULAR PREPROCESSING (run_preprocessing.py +src/preprocessing)│
│                                                                         │
│ source_router → image_extractor → table_extractor → agent_router        │
│      → text_cleaner → markdown_assembler → checkpoint → pg_loader       │
│                                                                         │
│ Output: clean Markdown, JSON packets, processed images,                 │
│         pre-vector PostgreSQL tables                                    │
└───────────────────────────────────┬─────────────────────────────────────┘
                                    ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ STAGE 3 — STORAGE PIPELINE (run_pipeline.py + src/pipeline)             │
│                                                                         │
│ LOADED → PREPROCESSED → CHUNKED → EMBEDDED → STORED → VERIFIED          │
│          images + markers   token chunks   BGE-M3     pgvector 15 checks│
│                                                                         │
│ Output: enhanced Markdown, chunk JSONL, embeddings, verification report │
└───────────────────────────────────┬─────────────────────────────────────┘
                                    ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ STAGE 4 — RETRIEVAL (run_retrieval.py + src/retrieval)                  │
│                                                                         │
│ Question → BGE-M3 query vector + PostgreSQL full-text + structured ID   │
│          → RRF fusion → local cross-encoder rerank → top 6 evidence     │
│                                                                         │
│ Output: ranked evidence chunks with citations and scores (read-only)    │
└───────────────────────────────────┬─────────────────────────────────────┘
                                    ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ STAGE 5 — ANSWER GENERATION (run_answer_generation.py)                  │
│                                                                         │
│ Question CSV → retrieval + table enrichment → Gemini JSON answer        │
│              → citation validation → save JSONL + summary CSV           │
│                                                                         │
│ Also reused by the UI; the UI additionally supports local Ollama models │
└───────────────────────────────────┬─────────────────────────────────────┘
                                    ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ STAGE 6 — CHAT UI (run_ui.py + ui/)                                     │
│                                                                         │
│ ChatGPT-style web app: conversations sidebar, model picker              │
│ (Gemini / local Ollama qwen2.5:7b), cited answers, evidence viewer      │
│                                                                         │
│ Output: conversations + messages saved in PostgreSQL                    │
│         (chat_conversations, chat_messages)                             │
└─────────────────────────────────────────────────────────────────────────┘
```

---

## 3. Important terms explained simply

| Term | Simple meaning |
| :--- | :--- |
| **Circular / Notification** | An official RBI communication to banks and financial institutions. |
| **Active circular** | A circular currently in force. The chatbot searches **only** these. |
| **Withdrawn circular** | A circular that RBI has withdrawn or superseded. Stored for archive/audit, never used to answer as current law. |
| **HTML** | The code of a web page. RBI circular web pages contain the circular text plus website menus, forms and scripts. |
| **PDF** | The official downloadable document format. Sometimes contains the full circular when the web page is only a short cover letter. |
| **DOM** | The structured tree of elements in an HTML page (headings, paragraphs, tables, images). The preprocessing walks this tree. |
| **Noise** | Website clutter we do not want: navigation menus, scripts, PDF download icons, decorative micro-icons. |
| **Markdown (`.md`)** | A simple plain-text formatting language (`#` headings, `**bold**`, `-` lists, `|` tables). Easy for humans to read and for programs to parse. |
| **JSON** | A structured data file format (`{"key": "value"}`). Used for metadata packets and machine-to-machine handoff. |
| **JSONL** | JSON Lines — one JSON object per line, used for chunk files and answer logs. |
| **Metadata** | Descriptive information about a document: title, date, circular number, department, year, lifecycle status. |
| **`doc_uid`** | Unique document ID used everywhere. Examples: `active_13752`, `withdrawn_13065`. |
| **`circular_id`** | RBI's numeric page ID for a circular (for example `12776`). Used in citations. |
| **Anchor / marker** | A placeholder inserted into text while processing. Example: `[[TABLE_REF: active_13752_tbl_01]]`, later replaced with the real table. |
| **RAG (Retrieval-Augmented Generation)** | A technique where an AI first **retrieves** relevant source passages and then **generates** an answer using only those passages. |
| **Chunk** | A small piece of a document (about 800 tokens) that fits the embedding and LLM context limits. |
| **Token** | A word piece used by language models. Roughly ¾ of a word in English. Chunk sizes are measured in tokens, not characters. |
| **Tokenizer** | The component that splits text into tokens. Here we use the exact tokenizer of the `BAAI/bge-m3` model. |
| **Overlap** | A small part (140 tokens) repeated at the start of the next chunk so information spanning a chunk boundary is not lost. |
| **Embedding / vector** | A list of numbers (here 1,024 numbers) that captures the meaning of text. Similar meanings produce similar vectors. |
| **BGE-M3** | A free, open-source, multilingual embedding model by BAAI. Runs locally on CPU/GPU; no API key needed. It produces 1,024-dimensional vectors. |
| **Provenance** | Recorded proof of where an embedding came from: model name, dimension, model revision (`commit hash`) and timestamp. Prevents accidentally mixing vectors from different models. |
| **Cache** | A local SQLite store of already-computed vectors so unchanged text is never embedded twice. |
| **PostgreSQL** | A relational database server. All structured data and vectors are stored here. |
| **pgvector** | A PostgreSQL extension that adds a `vector` column type and similarity search indexes. |
| **HNSW index** | An approximate nearest-neighbour index for fast vector search as the corpus grows. |
| **Cosine similarity** | A measure of how similar two vectors are in direction. Because vectors are L2-normalised, cosine similarity equals the dot product. |
| **Full-text search (FTS)** | Keyword search using PostgreSQL's `tsvector`/`tsquery` and a GIN index. Complements semantic vector search. |
| **`tsvector` / `tsv`** | PostgreSQL's pre-processed searchable word list generated automatically from `chunk_text`. |
| **RRF (Reciprocal Rank Fusion)** | A simple way to combine ranked lists from different search methods: each list contributes `1 / (k + rank)`. Here `k = 60`. |
| **Reranker / cross-encoder** | A model that reads the question and a candidate chunk **together** and scores relevance from 0 to 1. More accurate than vector similarity alone. Here local `BAAI/bge-reranker-base`. |
| **Evidence** | The final chunks selected for answering, each with metadata, scores and identity checks. |
| **Citation** | Proof attached to an answer: circular ID, reference number, section heading, chunk ID and optional quote. |
| **`answer_status`** | Either `answered` or `insufficient_evidence` (plus `error`/`blocked` on failures). Enforces honest refusals. |
| **Grounding / hallucination** | Grounding means the answer is based only on retrieved evidence. Hallucination means inventing facts not in evidence; the prompt and citation checks reduce this. |
| **Gemini** | Google's AI model API used for answer generation. Requires `GEMINI_KEYS` in `.env`. |
| **Ollama** | A tool that runs open-source language models locally on your computer. Used here as the local answer-generation provider (default `qwen2.5:7b`). |
| **Checkpoint** | Saved progress state allowing interrupted runs to resume without repeating finished work. |
| **Stage ledger** | A database table (`pipeline_stage_runs`) recording every stage attempt with status, timing, input/output and errors. |
| **Idempotent** | Safe to run more than once without creating duplicates. |
| **Session / WAF** | RBI's website uses bot/security protection; downloads use browser-like sessions and polite delays. |

---

## 4. Current project status snapshot

At the time of writing (22 December 2026), the database contains:

| Item | Count / status |
| :--- | :--- |
| Total documents (`circulars`) | **689** |
| Active circulars | **605** |
| Withdrawn circulars | **84** |
| Total chunks (`circular_chunks`) | **3,510** |
| Chunks with embeddings | **3,510** (100%) |
| Active-scope chunks searchable by retrieval | **2,744** |
| Embedding model | `BAAI/bge-m3`, 1,024 dimensions, local |
| Reranker | `BAAI/bge-reranker-base`, local |
| Latest storage verification | **PASS — 15/15 checks** (report in `data/processed/checkpoints/reports/`) |
| Existing batch answers | `data/processed/answer_generation/gemini-2.5-flash_answers.jsonl` — **11 completed records** (`Q001`–`Q011`) |
| Chat UI conversations imported into DB | **11** existing answers auto-imported and visible |
| PostgreSQL container | `rbi-pgvector` on port **5433** |
| Chat tables | `chat_conversations`, `chat_messages` (created automatically by UI) |

Counts change as data is reprocessed. Always confirm with the SQL checks in section 17.

---

## 5. Project files and folders

### 5.1 Top-level scripts

| File | Purpose |
| :--- | :--- |
| `ingest_notifications.py` | Stage 1 — downloads active RBI notifications (raw HTML + authentic PDF), extracts text, stores in SQLite, exports CSV/JSON. |
| `extract_withdrawn_circulars.py` | Stage 1 — scrapes the withdrawn circulars catalogue (10,800 records across three sections). |
| `scrape_circular_details.py` | Stage 1 — visits each withdrawn circular page and extracts PDF links, circular numbers, titles, withdrawal notices and page text. |
| `download_all_contents.py` | Stage 1 — archives pure HTML and official PDFs for withdrawn circulars and updates catalogues. |
| `run_preprocessing.py` | Stage 2 — orchestrates modular preprocessing and optional PostgreSQL loading. |
| `run_pipeline.py` | Stage 3 — CLI for chunking, embedding, storage and verification. |
| `run_retrieval.py` | Stage 4 — CLI for retrieval (`ask`), identity audit (`audit-identity`) and evaluation (`evaluate`). |
| `run_answer_generation.py` | Stage 5 — batch answer generation for a question CSV using Gemini, saving JSONL + summary CSV. |
| `run_ui.py` | Stage 6 — launches the ChatGPT-style web UI server. |
| `test_env.py` | Small environment check script. |
| `check_urls.py`, `test_parser.py`, `test_parallel_fetch.py` | Small helper/test scripts from earlier development. |
| `analyze_corpus.py` | Corpus analysis helper script. |

### 5.2 Stage 2 — `src/preprocessing/`

| File | Purpose |
| :--- | :--- |
| `config.py` | Paths, `.env` loading, `PgConfig`, `AgentConfig`, directory creation. |
| `source_router.py` | Selects documents by scope/year/UIDs and chooses extraction strategy (`HTML_PRIMARY`, `HTML_COVER_PLUS_PDF`, `METADATA_CARD`). |
| `image_extractor.py` | Filters UI noise, downloads genuine images into per-circular folders, records surrounding context, detects CSS watermarks, inserts `[[IMAGE_REF]]` anchors. |
| `table_extractor.py` | Detects real content tables (ignores layout wrappers), unfolds merged `rowspan`/`colspan` cells to a 2D grid, creates Markdown + semantic HTML + JSON, inserts `[[TABLE_REF]]` anchors. |
| `agent_router.py` | Optional pluggable LLM boundary for image description and complex-table summaries, with deterministic offline fallback. |
| `text_cleaner.py` | Converts cleaned HTML DOM to verbatim Markdown; extracts PDF enclosure text; builds synthetic metadata cards for records without HTML. |
| `markdown_assembler.py` | Injects tables/images at anchors, adds YAML frontmatter and withdrawn warning, writes Markdown + JSON packets atomically. |
| `checkpoint.py` | Dual-sink logging and atomic preprocessing checkpoint + per-document audit reports. |
| `pg_loader.py` | Creates database/schema and performs idempotent transactional upserts into pre-vector tables. |
| `schema.sql` | Pre-vector PostgreSQL schema: `circulars`, `circular_images`, `circular_tables`, `preprocessing_checkpoints`, and two views. |

### 5.3 Stage 3 — `src/pipeline/`

| File | Purpose |
| :--- | :--- |
| `config.py` | Chunking, embedding, image and path settings loaded from `.env`. |
| `document_loader.py` | Discovers Stage-2 JSON packets and loads them as `DocumentRecord` objects. |
| `metadata.py` | Metadata normalization and validation without inventing values. |
| `cleaning.py` | Conservative whitespace/encoding cleanup. |
| `image_tracking.py` | Independent per-image extraction with fallback methods and `IMAGE_START`/`IMAGE_END` markers. |
| `chunking.py` | Tokenizer, atomic unit extraction, oversized table/prose splitting, greedy packing, token-exact overlap. |
| `embeddings.py` | Local BGE-M3 backend, dimension check, revision capture, batching, normalization, SQLite vector cache. |
| `llm_client.py` | Gemini/OpenRouter key rotation client for optional VLM image transcription; legacy remote embedding path. |
| `db.py` | PostgreSQL connection, schema application, safe dimension migration, vector literal formatting. |
| `repository.py` | All SQL writes/reads for chunks, embeddings, image extractions, stages and ledger. |
| `orchestrator.py` | Runs stages per document, handles resume, worker pool, error isolation and stale-run cleanup. |
| `checkpoint.py` | Thread-safe JSON mirror of per-document stage progress. |
| `verification.py` | 15 storage quality checks and Markdown report renderer. |
| `logging_utils.py` | Pipeline logging to `logs/pipeline.log` + stdout. |
| `schema.sql` | Post-vector PostgreSQL schema with `vector(1024)` column and HNSW index. |

### 5.4 Stage 4 — `src/retrieval/`

| File | Purpose |
| :--- | :--- |
| `config.py` | Retention/retrieval settings from `.env`; hard-coded ACTIVE-only scope. |
| `identity.py` | Reference normalization, ACTIVE/WITHDRAWN twin classification, read-only identity index. |
| `search.py` | Vector search, IDF-weighted full-text search, structured ID/reference lookup. |
| `reranker.py` | Local BGE cross-encoder reranker (0..1 scores). |
| `pipeline.py` | `RetrievalEngine`: fusion, reranking, selection, identity checks, evidence formatting, `format_context()`. |
| `evaluation.py` | Recall@k, MRR, refusal-rate evaluation harness. |

### 5.5 Stage 6 — `ui/` and root

| File | Purpose |
| :--- | :--- |
| `run_ui.py` | Root launcher for the chat UI (`--host`, `--port`). |
| `ui/__init__.py` | Marks `ui` as a Python package. |
| `ui/config.py` | UI-specific configuration (host/port, Ollama settings, Gemini model list, import directory). |
| `ui/schema.sql` | New additive PostgreSQL tables `chat_conversations` and `chat_messages`. |
| `ui/store.py` | Saves/loads conversations and messages; auto-imports existing answer-generation JSONL files; idempotent. |
| `ui/answer_service.py` | Retrieval wrapper + Gemini/Ollama answer generation + citation validation. |
| `ui/server.py` | Standard-library HTTP server with static file serving and JSON API endpoints. |
| `ui/static/index.html` | Chat UI page structure. |
| `ui/static/styles.css` | Responsive ChatGPT-like styling with light/dark auto theme. |
| `ui/static/app.js` | Frontend logic: chat state, model picker, markdown rendering, citations, evidence viewer, conversations. |

### 5.6 Generated data and docs

| Path | Contents |
| :--- | :--- |
| `data/notifications/html/`, `data/notifications/pdfs/` | Raw active notification HTML and PDF files. |
| `data/html/`, `data/pdfs/` | Raw withdrawn circular HTML and PDF files. |
| `data/rbi_withdrawn_circulars.db` | SQLite holding raw ingestion tables (`active_notifications`, `withdrawn_circulars`, `circular_link_details`). |
| `data/active_notifications.json/.csv` | Active notifications catalogue. |
| `data/all_withdrawn_circulars.json/.csv` | Withdrawn circulars catalogue. |
| `data/processed/markdown/<active|withdrawn>/` | Stage-2 clean Markdown files. |
| `data/processed/json/<active|withdrawn>/` | Stage-2 canonical JSON packets. |
| `data/processed/images/<active|withdrawn>/<circular_id>/` | Archived genuine images. |
| `data/processed/markdown_enhanced/<active|withdrawn>/` | Stage-3 Markdown with image extraction markers. |
| `data/processed/chunks/<active|withdrawn>/` | Per-document chunk JSONL files. |
| `data/processed/checkpoints/preprocess_checkpoint.json` | Stage-2 resume state. |
| `data/processed/checkpoints/pipeline_stages.json` | Stage-3 local stage mirror. |
| `data/processed/checkpoints/embedding_cache.sqlite` | SQLite vector cache. |
| `data/processed/checkpoints/reports/` | Per-document preprocessing reports and storage/retrieval verification reports. |
| `data/processed/answer_generation/` | Batch answer JSONL and summary CSV files. |
| `logs/preprocessing.log` | Stage-2 log. |
| `logs/pipeline.log` | Stage-3 log. |
| `evaluation/qa_set.csv` | Starter retrieval evaluation questions. |
| `docs/RETRIEVAL_GUIDE.md`, `docs/RETRIEVAL_RULES.md` | Retrieval layer guide and rules. |
| `docs/DATABASE_STORAGE_GUIDE.md` | Database storage guide. |
| `pipeline-18.md`, `ingestion-18.md`, `imp-15-12.md`, `preprocess-storage.md`, `PREPROCESSING_ARCHITECTURE_AND_RESEARCH.md`, `PROJECT_ISSUES_FINDINGS_LOG.md`, `SETUP_GUIDE.md` | Detailed project notes and historical implementation documentation. |
| `langchain-research.md` | Research notes comparing LangChain integration options. |
| `test_question-21.csv` | Question bank used for batch answer generation (900 rows in the current file). |
| `backup_*.dump`, `backup_before_dedupe.sql` | Database backups (untracked; keep safe, do not commit). |

---

## 6. Prerequisites

| Requirement | Why | Check command |
| :--- | :--- | :--- |
| **Windows 10/11** (examples use PowerShell) | Development environment. Linux/macOS work with equivalent commands. | — |
| **Python 3.12** | Runs all scripts. The project has a virtual environment in `venv/`. | `.\venv\Scripts\python.exe --version` |
| **Docker Desktop** | Runs PostgreSQL + pgvector in a container named `rbi-pgvector`. | `docker ps` |
| **PostgreSQL 18 + pgvector** (Docker image) | Stores documents, chunks, vectors, stages and chats. | `docker exec rbi-pgvector psql --version` |
| **Internet** (first run only) | Downloads Python packages, Hugging Face models, RBI source files, Gemini API calls. | — |
| **Gemini API keys** (optional if using local model) | Cloud answer generation via Google Gemini. At least one key in `GEMINI_KEYS`. | `api/models` shows available |
| **Ollama** (optional if using Gemini) | Runs local answer models on your machine. Recommended model: `qwen2.5:7b`. | `ollama list` |
| **Disk space** | BGE-M3 (~2.2 GB), BGE reranker (~1.1 GB), Ollama model (~4.7 GB), database and raw data. | — |

> **Do not commit `.env`** — it contains PostgreSQL password and API keys.

---

## 7. Step-by-step setup

All commands below are run from the project folder:

```powershell
cd D:\rbi-circulars-chatbot
```

### 7.1 Open the project and activate the virtual environment

A virtual environment already exists in `venv/`. To create one from scratch (only if missing):

```powershell
python -m venv venv
```

Activate it (or simply call `.\venv\Scripts\python.exe` directly as shown in all commands):

```powershell
.\venv\Scripts\Activate.ps1
```

If PowerShell blocks scripts:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\venv\Scripts\Activate.ps1
```

Verify Python version:

```powershell
.\venv\Scripts\python.exe --version
# Expected: Python 3.12.x
```

### 7.2 Install Python dependencies

Install the CPU version of PyTorch first (smaller download; GPU is optional):

```powershell
.\venv\Scripts\python.exe -m pip install --upgrade pip
.\venv\Scripts\python.exe -m pip install torch --index-url https://download.pytorch.org/whl/cpu
```

Install the base and preprocessing/storage/retrieval/answer dependencies:

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe -m pip install -r requirements-preprocess.txt
```

What these provide (already installed in the current `venv/`):

- `requests`, `beautifulsoup4`, `python-dotenv`, `pillow`, `pymupdf`, `pdfplumber`, `PyYAML` — ingestion and preprocessing.
- `psycopg2-binary` — PostgreSQL driver.
- `google-genai` — Gemini answer generation.
- `sentence-transformers`, `transformers`, `torch`, `numpy`, `tiktoken` — local embeddings, reranker and tokenizer.

The UI itself uses only the **Python standard library** and already-installed packages (`requests`, `psycopg2`), so no extra UI dependency is needed.

Quick sanity check:

```powershell
.\venv\Scripts\python.exe -c "import torch, sentence_transformers, psycopg2, google.genai, requests; print('deps ok')"
```

Expected: `deps ok`

### 7.3 Start PostgreSQL + pgvector

Start the existing Docker container:

```powershell
docker start rbi-pgvector
docker ps
```

Expected: a row containing `rbi-pgvector` and status `Up`.

If the container does not exist yet, create one (example):

```powershell
docker run -d --name rbi-pgvector `
  -e POSTGRES_PASSWORD=postgres `
  -e POSTGRES_DB=rbi_circulars `
  -p 5433:5432 `
  pgvector/pgvector:pg18
```

Check connectivity using `.env` credentials:

```powershell
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT version();"
```

Expected: PostgreSQL version text. The current `.env` uses host `localhost`, port `5433`, database `rbi_circulars`, user `postgres`.

### 7.4 Create and edit `.env`

If `.env` does not exist, copy the example:

```powershell
Copy-Item .env.example .env
```

Open `.env` and set values. **Never share this file or commit it.**

| Variable | Example / default | Required? | Purpose |
| :--- | :--- | :--- | :--- |
| `PGHOST` | `localhost` | Yes | PostgreSQL host. |
| `PGPORT` | `5433` | Yes | Docker-mapped PostgreSQL port. |
| `PGDATABASE` | `rbi_circulars` | Yes | Database name. |
| `PGUSER` | `postgres` | Yes | Database user. |
| `PGPASSWORD` | `postgres` (your value) | Yes | Database password. |
| `DATABASE_URL` | empty | Optional | Full connection URL alternative to individual PG keys. |
| `EMBED_PROVIDER` | `local` | Yes | Local embedding provider (`local` uses BGE-M3; no API keys). |
| `EMBEDDING_MODEL` | `BAAI/bge-m3` | Yes | Embedding model id. |
| `EMBEDDING_REVISION` | `5617a9f61b028005a4858fdac845db406aefb181` | Yes | Pinned model revision for reproducibility. |
| `EMBED_DIM` | `1024` | Yes | Must match model output; used for DB vector column. |
| `EMBED_DEVICE` | `cpu` | Optional | `cpu` or `cuda` if available. |
| `EMBED_BATCH_SIZE` | `16` | Optional | Texts per model forward pass. |
| `EMBED_NORMALIZE` | `1` | Optional | L2-normalize vectors (required for cosine == dot). |
| `EMBED_MAX_SEQ_LENGTH` | `1024` | Optional | Max tokens per embedded chunk. |
| `CHUNK_MAX_TOKENS` | `800` | Optional | Target maximum chunk body size. |
| `CHUNK_OVERLAP_TOKENS` | `140` | Optional | Token overlap between consecutive chunks (~17.5%). |
| `CHUNK_MIN_TOKENS` | `40` | Optional | Minimum size for trailing prose chunks. |
| `TOKENIZER_NAME` | `BAAI/bge-m3` | Optional | Exact tokenizer used for counting. |
| `TOKENIZER_REVISION` | same pinned hash | Optional | Tokenizer revision. |
| `GEMINI_VLM_MODEL` | `gemini-2.5-flash` | Optional | Optional image transcription model. |
| `GEMINI_EMBED_MODEL` | `gemini-embedding-001` | Optional | Legacy remote embedding path (not used by default). |
| `GEMINI_KEYS` | comma-separated keys | Required for Gemini answers | Gemini API keys rotated by the answer layer and UI. |
| `API_KEYS` | comma-separated keys | Optional | OpenRouter keys (VLM failover/legacy). |
| `LLM_PROVIDER`, `LLM_API_KEY`, `LLM_MODEL` | empty or `openai` + key | Optional | Optional preprocessing image/complex-table agent. |
| `ANSWER_MODEL` or `GEMINI_ANSWER_MODEL` | `gemini-2.5-flash` | Optional | Default Gemini answer model. |

Optional retrieval variables (defaults are in `src/retrieval/config.py`):

| Variable | Default | Meaning |
| :--- | :--- | :--- |
| `RETRIEVAL_VECTOR_K` | `50` | Vector candidates. |
| `RETRIEVAL_FTS_K` | `50` | Full-text candidates. |
| `RETRIEVAL_RRF_K` | `60` | RRF smoothing constant. |
| `RETRIEVAL_STRUCTURED_BOOST` | `1.0` | Boost for quoted circular-id/reference matches. |
| `RETRIEVAL_RERANK` | `1` | Enable local reranker. |
| `RETRIEVAL_RERANK_MODEL` | `BAAI/bge-reranker-base` | Local cross-encoder model. |
| `RETRIEVAL_RERANK_DEVICE` | `cpu` | Reranker device. |
| `RETRIEVAL_RERANK_BATCH` | `8` | Reranker batch size. |
| `RETRIEVAL_RERANK_LOCAL_ONLY` | `1` | Never download/reach network for reranker. |
| `RETRIEVAL_RERANK_CANDIDATES` | `12` | Candidates sent to reranker. |
| `RETRIEVAL_RERANK_MAX_CHARS` | `1000` | Title + heading + body prefix length per candidate. |
| `RETRIEVAL_CANDIDATE_MAX_PER_CIRCULAR` | `3` | Diversity cap before reranking. |
| `RETRIEVAL_FINAL_K` | `6` | Final evidence chunks. |
| `RETRIEVAL_MAX_PER_CIRCULAR` | `2` | Final diversity cap. |
| `RETRIEVAL_AVOID_ADJACENT` | `1` | Skip adjacent overlapping chunks of same doc. |
| `RETRIEVAL_MIN_RERANK_SCORE` | `0.10` | Relevance gate for reranked hits. |
| `RETRIEVAL_STRONG_RERANK_SCORE` | `0.50` | "strong" confidence threshold. |
| `RETRIEVAL_MIN_VECTOR_SCORE` | `0.30` | Gate when reranker disabled. |

Optional UI/answer variables (defaults in `ui/config.py` and `ui/answer_service.py`):

| Variable | Default | Meaning |
| :--- | :--- | :--- |
| `UI_HOST` | `127.0.0.1` | UI bind host. |
| `UI_PORT` | `8000` | UI port. |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Ollama server URL. |
| `OLLAMA_ANSWER_MODEL` | `qwen2.5:7b` | Recommended local answer model. |
| `OLLAMA_NUM_CTX` | `12288` | Local model context window (must fit prompt + answer). |
| `OLLAMA_NUM_PREDICT` | `4096` | Max output tokens for local model. |
| `OLLAMA_TIMEOUT_SECONDS` | `600` | Local model request timeout. |
| `OLLAMA_KEEP_ALIVE` | `15m` | How long Ollama keeps model loaded. |
| `OLLAMA_EXCLUDE_SUBSTRINGS` | `coder,embed,nomic,medgemma` | Hide non-general local models from picker. |
| `GEMINI_MODELS` | empty | Extra comma-separated Gemini model ids for picker. |
| `ANSWER_TEMPERATURE` | `0.0` | Answer generation temperature. |
| `ANSWER_MAX_OUTPUT_TOKENS` | `4096` | Gemini output token cap. |
| `ANSWER_TOP_K` | `0` | 0 = use retrieval default `RETRIEVAL_FINAL_K`. |
| `UI_TABLE_ENRICHMENT` | `1` | Append table markdown from `circular_tables` when evidence references a table marker. |

### 7.5 (Optional) Set up Ollama and a local answer model

If you want to answer using a local model instead of Gemini:

1. Install Ollama (already installed on this machine at `C:\Users\Mehak\AppData\Local\Programs\Ollama\ollama.exe`).
2. Start the Ollama server if it is not already running:
   ```powershell
   ollama serve
   ```
   (The desktop app also starts it automatically.)
3. Check installed models:
   ```powershell
   ollama list
   ```
4. Pull the recommended model if missing:
   ```powershell
   ollama pull qwen2.5:7b
   ```

**Why `qwen2.5:7b`?** It follows instructions reliably, handles long contexts (32k), produces valid JSON well, and is strong at factual/regulatory answers with citations. Other general models already available on this machine are `llama3.1:8b` and `mistral:7b`; the UI shows them too. Coding models (`qwen2.5-coder`) and medical models (`medgemma`) are hidden by default because they are not ideal for general RBI answer generation.

### 7.6 Verify configuration

```powershell
.\venv\Scripts\python.exe -c "from src.pipeline.config import EMBED, CHUNK; print(EMBED.provider, EMBED.model, EMBED.dim); print(CHUNK.max_tokens, CHUNK.overlap_tokens, CHUNK.tokenizer_name)"
```

Expected output:

```
local BAAI/bge-m3 1024
800 140 BAAI/bge-m3
```

Check database and existing tables:

```powershell
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "\dt"
```

Expected tables include `circulars`, `circular_chunks`, `circular_images`, `circular_tables`, `image_extractions`, `pipeline_stages`, `pipeline_stage_runs`, `preprocessing_checkpoints` (and, after UI startup, `chat_conversations`, `chat_messages`).

> If you already have the populated database and data folders, you can skip directly to Stage 4 (retrieval), Stage 5 (batch answers), or Stage 6 (UI). Stages 1–3 show how the data was built and how to rebuild or extend it.

---

## 8. Stage 1 — Raw ingestion and archiving

### 8.1 What it does

Downloads RBI material **once** and stores it locally in raw form so later stages never depend on the live RBI website. It keeps two formats side by side: pure HTML and the official PDF.

### 8.2 Why it is needed

- RBI pages change, get withdrawn, or block repeated scraping.
- Preprocessing logic will evolve; keeping raw files means we can re-parse without re-downloading.
- HTML and PDF complement each other: HTML has structured content/images; PDF carries official annexes and notices.
- Raw metadata (title, date, department, circular number, URL) is needed for filtering, citations and audit.

### 8.3 Active notifications — `ingest_notifications.py`

**What it does, step by step**

1. Discovers active notifications from the latest page and from yearly archive listings (2025, 2026) using an ASP.NET POST form for year selection.
2. For each circular:
   - Downloads the webpage and extracts only the circular body container (`#doublescroll` / `#NotificationUser`), removing website boilerplate.
   - Saves pure HTML to `data/notifications/html/notification_<id>.html`.
   - Starts a session, visits the circular page to obtain WAF cookies, then downloads the official PDF with `Referer` headers; validates the bytes start with `%PDF`.
   - Saves PDF to `data/notifications/pdfs/notification_<id>.pdf`.
   - Extracts HTML text and PDF text (PyMuPDF) and collects embedded reference sub-links as JSON.
3. Stores each record in SQLite table `active_notifications` inside `data/rbi_withdrawn_circulars.db`.
4. Exports all records to `data/active_notifications.csv` and `data/active_notifications.json`.
5. Writes per-circular telemetry under `data/checkpoints/reports/`.
6. Re-runs skip records already `RAW_STORED` with an existing local PDF (resumable).

**Commands**

```powershell
# Test on 5 notifications
.\venv\Scripts\python.exe ingest_notifications.py --limit 5

# Full active ingestion for 2025 and 2026
.\venv\Scripts\python.exe ingest_notifications.py --years 2025,2026 --workers 2 --delay 0.3
```

**Expected output**

- Console logs per circular (`RAW_STORED`) and a summary.
- Files under `data/notifications/html/` and `data/notifications/pdfs/`.
- `data/active_notifications.json` and CSV populated.
- SQLite `active_notifications` table populated.

**How to verify**

```powershell
# Check file counts
(Get-ChildItem data\notifications\html\*.html).Count
(Get-ChildItem data\notifications\pdfs\*.pdf).Count

# Check catalogue
.\venv\Scripts\python.exe -c "import json; d=json.load(open('data/active_notifications.json',encoding='utf-8')); print(len(d)); print(d[0]['circular_id'], d[0]['has_html'], d[0]['html_local_path'])"

# Check SQLite table
.\venv\Scripts\python.exe -c "import sqlite3; c=sqlite3.connect('data/rbi_withdrawn_circulars.db').cursor(); print(c.execute('SELECT COUNT(*) FROM active_notifications').fetchone())"
```

Expected: counts match the catalogue; first record shows a valid HTML path and `has_html=True`.

### 8.4 Withdrawn circulars — three scripts

Withdrawn circulars are archived in three layers.

**A. `extract_withdrawn_circulars.py` — base catalogue**

- Scrapes the withdrawn circular portal across the three sections: RRA 2.0, Department of Regulation, Department of Supervision.
- Parses tables into structured rows; separates HTML page URLs (`url`), direct PDF URLs (`pdf_url`), `subject_url`, `circular_number_url`.
- Saves:
  - `data/all_withdrawn_circulars.csv` and `.json`
  - section CSVs
  - SQLite table `withdrawn_circulars`

**B. `scrape_circular_details.py` — deep page details**

- Visits each linked HTML circular page with polite delays.
- Extracts official PDF link/size, master RBI circular number, title, date, addressed-to, withdrawal notice and page text.
- Saves `data/circular_link_details.csv`, `.jsonl` and SQLite table `circular_link_details`.

**C. `download_all_contents.py` — raw HTML and PDF archiver**

- Stores the pure inner HTML body of each withdrawn circular in `data/html/circular_<id>.html`.
- Downloads official PDFs to `data/pdfs/`.
- Extracts both HTML text and PDF text with PyMuPDF and stores them side by side, plus `sub_links`.
- Updates master catalogues with local paths, `has_html`, text character counts (`html_text_chars`, `pdf_text_chars`) used later by preprocessing.

**Commands**

```powershell
.\venv\Scripts\python.exe extract_withdrawn_circulars.py
.\venv\Scripts\python.exe scrape_circular_details.py
.\venv\Scripts\python.exe download_all_contents.py
```

**How to verify**

```powershell
.\venv\Scripts\python.exe -c "import json; d=json.load(open('data/all_withdrawn_circulars.json',encoding='utf-8')); print('records', len(d)); print(sum(1 for r in d if r.get('has_html')), 'with html')"
(Get-ChildItem data\html\*.html -ErrorAction SilentlyContinue).Count
(Get-ChildItem data\pdfs\*.pdf -ErrorAction SilentlyContinue).Count
```

Expected: JSON record count matches the portal catalogue (10,800 historical rows in the raw catalogue; only 2025–2026 scoped rows are used downstream). HTML/PDF counts match records with local files.

---

## 9. Stage 2 — Modular preprocessing

Entry point: `run_preprocessing.py`  
Modules: `src/preprocessing/`  
Scope: **Active notifications with HTML (2025–2026)** and **withdrawn circulars strictly from 2025–2026**.

### 9.1 Why preprocessing is needed

Raw RBI pages are not ready for a chatbot:

- Website menus, forms, scripts and PDF icons need removal.
- Tables often use merged cells (`rowspan`/`colspan`) that break naive table parsers.
- Images must be saved and linked, not lost.
- The text must remain legally faithful — no rewriting of regulatory wording.
- Machine-readable metadata and consistent JSON packets are needed by Stage 3.

### 9.2 Modular preprocessing steps (per circular)

#### Step A — Select tasks and choose a source strategy (`source_router.py`)

- Reads `data/active_notifications.json` and `data/all_withdrawn_circulars.json`.
- Keeps target years and rows with valid local HTML.
- Creates a `CircularTask` with normalized fields: `doc_uid` (`active_<id>` / `withdrawn_<id>`), circular id, title, dates, numbers, department, URLs, local HTML/PDF paths and text character counts.
- Chooses one of three strategies:
  - `METADATA_CARD` — no local HTML. Builds a synthetic metadata-only card (useful for withdrawn records listed without text).
  - `HTML_COVER_PLUS_PDF` — HTML exists but PDF text is much larger (`pdf_chars > max(html_chars × 1.3, html_chars + 1500)`). Processes HTML and appends full PDF text as an enclosed document.
  - `HTML_PRIMARY` — HTML is the main source.
- Supports CLI filters: scope, years, sample suite (5 curated edge cases), explicit UIDs, limit and force.

#### Step B — Extract and archive images (`image_extractor.py`)

- Scans all `<img>` tags.
- Removes UI noise: `pdf.gif`, `_img_0.gif`, `APDF_` button icons, site icons (utkarsh, accessibility, print, spacer).
- Downloads genuine images to:
  `data/processed/images/<active|withdrawn>/<circular_id>/<doc_uid>_img_<seq>.<ext>`
  (atomic write via `.tmp`; reuses already-downloaded files).
- Validates with Pillow; skips micro-icons smaller than 45×45 px.
- Captures up to 280 characters of preceding and following real text as context.
- Calls `AgentRouter.describe_image()` for a description (or offline context-only description).
- Replaces each `<img>` in the DOM with `[[IMAGE_REF: <image_id>]]` so its exact position is preserved.
- Detects withdrawn CSS background watermark URLs without treating them as content images.

**Why:** images and diagrams are archived separately for audit, while inline anchors keep their reading position.

#### Step C — Extract content tables (`table_extractor.py`)

- Scans `<table>` elements and ignores layout wrappers via `_is_real_data_table()`:
  - tables containing nested tables
  - single-row `class="td"` prose wrappers
  - single-cell PDF button bars
  - requires at least 2 columns, or `tablebg` class with at least 2 rows.
- Unfolds `rowspan` / `colspan` into a complete 2D grid; each cell becomes single-line text with links preserved as Markdown links and pipes escaped.
- Produces three representations:
  - `table_markdown` — GitHub-flavored Markdown table
  - `table_html` — clean semantic HTML preserving row/column spans
  - `table_json` — headers and rows (or raw matrix if headers duplicate)
- Lifts a single repeated first-row caption above the table when appropriate.
- If merged cells are present, calls `AgentRouter.summarize_complex_table()` for an optional summary and records `is_complex_merged`, `extraction_method` (`DETERMINISTIC_FLAT`, `DETERMINISTIC_2D_UNFOLD`, or `AGENT_REASONED`) and `agent_status`.
- Replaces each real table in the DOM with `[[TABLE_REF: <table_id>]]`.

**Why:** merged-cell tables are common in RBI documents; unfolding makes them searchable and readable without losing the original HTML.

#### Step D — Optional agent layer (`agent_router.py`)

- `describe_image()` and `summarize_complex_table()` call an OpenAI-compatible model **only if** `LLM_PROVIDER=openai` and `LLM_API_KEY` are set.
- Otherwise it never fails; it returns deterministic offline context/summary records so the pipeline runs fully offline.

**Why:** expensive AI enrichment is optional and isolated; the deterministic pipeline works without any API key.

#### Step E — Convert HTML/PDF to Markdown (`text_cleaner.py`)

- **HTML path (`html_dom_to_markdown_blocks`)**:
  - removes `<script>`, `<style>` and the top PDF icon row (`APDF_...`)
  - uses the inner content of `table.td` layout wrapper if present
  - walks the DOM in reading order: headings, horizontal rules, ordered/unordered lists (including roman numerals), paragraphs with bold/italic/links, `<br>` line breaks
  - `<p class="head">` becomes `#` title (first match), `##` centered or `###` otherwise
  - preserves anchor-only paragraphs so tables/images stay in place
  - normalizes Unicode and whitespace without changing wording.
- **PDF path (`extract_clean_pdf_text`)**:
  - opens PDF with PyMuPDF, reads text blocks per page, sorts top-to-bottom then left-to-right
  - skips standalone page-number footers
  - adds `<!-- PDF_PAGE: n -->` markers
  - returns `(text, page_count)`; appended only for `HTML_COVER_PLUS_PDF` documents.
- **Metadata card path (`build_synthetic_metadata_card`)**:
  - for records without HTML, writes a short factual Markdown card with title, status, date, department and circular number.

#### Step F — Assemble Markdown and JSON (`markdown_assembler.py`)

- Replaces `[[TABLE_REF]]` anchors with an HTML comment (id, rows, cols, merged), the Markdown table and optional summary quote.
- Replaces `[[IMAGE_REF]]` anchors with an HTML comment (id, local path, dimensions), a figure label, a relative Markdown image link (works in previews), and agent/context notes.
- Adds YAML frontmatter with document metadata.
- For withdrawn documents adds a visible warning banner (`REGULATORY STATUS: WITHDRAWN`).
- Computes SHA-256 of the final Markdown.
- Writes atomically:
  - `data/processed/markdown/<active|withdrawn>/<doc_uid>.md`
  - `data/processed/json/<active|withdrawn>/<doc_uid>.json`

The JSON packet (`PreprocessedDocument`) is the contract used by Stage 3: metadata, clean Markdown, plain text, paths, hash, images list and tables list.

#### Step G — Checkpointing and logging (`checkpoint.py`)

- Logs to `logs/preprocessing.log` + stdout.
- Maintains `data/processed/checkpoints/preprocess_checkpoint.json`:
  - `PREPROCESSED` → files exist
  - `DB_SAVED` → persisted in PostgreSQL
  - `FAILED` → error stored, batch continues
- Writes a per-document report to `data/processed/checkpoints/reports/<doc_uid>.json`.
- On resume, skips a document only if its status is `PREPROCESSED`/`DB_SAVED` and its Markdown file still exists and is non-empty. `--force` reprocesses everything.

#### Step H — PostgreSQL pre-vector load (`pg_loader.py` + `schema.sql`)

- Creates the database if missing and applies `src/preprocessing/schema.sql`.
- Upserts in one transaction per document:
  - `circulars` — full metadata and clean Markdown
  - `circular_images` — replaced per document
  - `circular_tables` — replaced per document (Markdown, semantic HTML, JSONB)
  - `preprocessing_checkpoints` — status, content hash, duration
- Creates views `active_notifications_preprocessed` and `withdrawn_circulars_preprocessed`.
- If PostgreSQL credentials are missing, preprocessing still writes files and skips DB load gracefully.

### 9.3 Commands

```powershell
# Curated 5-circular test suite (covers flat tables, images, merged cells,
# PDF-heavy covering letter and withdrawn circulars), then load into PostgreSQL
.\venv\Scripts\python.exe run_preprocessing.py --sample-suite --load-pg

# Process everything in the target scope (2025–2026 active + withdrawn) and load to PostgreSQL
.\venv\Scripts\python.exe run_preprocessing.py --all --load-pg

# Useful options
.\venv\Scripts\python.exe run_preprocessing.py --scope active --limit 5 --force --load-pg
.\venv\Scripts\python.exe run_preprocessing.py --uids active_13752,active_13744 --load-pg
.\venv\Scripts\python.exe run_preprocessing.py --all --withdrawn-html-only --load-pg
.\venv\Scripts\python.exe run_preprocessing.py --all --html-only-no-pdf-enclosure --load-pg
```

### 9.4 Outputs and expected results

| Output | Location |
| :--- | :--- |
| Markdown per circular | `data/processed/markdown/<active|withdrawn>/<doc_uid>.md` |
| JSON packet | `data/processed/json/<active|withdrawn>/<doc_uid>.json` |
| Images | `data/processed/images/<active|withdrawn>/<circular_id>/` |
| Checkpoint | `data/processed/checkpoints/preprocess_checkpoint.json` |
| Per-doc reports | `data/processed/checkpoints/reports/<doc_uid>.json` |
| Log | `logs/preprocessing.log` |
| DB rows | `circulars`, `circular_images`, `circular_tables`, `preprocessing_checkpoints` |

Expected console line per circular resembles:

```
[1/5] PREPROCESSED active_13752 | strategy=HTML_PRIMARY | imgs=0 | tbls=2 (merged=False) | md=data/processed/markdown/active/active_13752.md | 0.42s
```

Final summary line:

```
=== PREPROCESSING SUMMARY === total=... | new=... | skipped=... | failed=0 | pg_loaded=... | elapsed=...s
```

### 9.5 How to verify Stage 2

```powershell
# 1. Check processed file counts
(Get-ChildItem data\processed\markdown\active\*.md).Count
(Get-ChildItem data\processed\json\active\*.json).Count

# 2. Inspect one Markdown file
Get-Content data\processed\markdown\active\active_13752.md -TotalCount 40

# 3. Check JSON packet has expected fields
.\venv\Scripts\python.exe -c "import json; d=json.load(open('data/processed/json/active/active_13752.json',encoding='utf-8')); print(d['doc_uid'], d['lifecycle_status'], d['table_count'], d['image_count'], len(d['clean_markdown']))"

# 4. Check database counts
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT lifecycle_status, COUNT(*) FROM circulars GROUP BY 1 ORDER BY 1;"
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT COUNT(*) AS images FROM circular_images; SELECT COUNT(*) AS tables FROM circular_tables;"
```

Expected: Markdown and JSON counts match processed documents; DB `circulars` count includes active + withdrawn; images/tables counts match JSON packets.

---

## 10. Stage 3 — Chunking, embedding and storage

Entry point: `run_pipeline.py`  
Modules: `src/pipeline/`

### 10.1 Why this stage exists

LLMs and embedding models have a fixed input limit. Documents must be split into coherent, size-bounded chunks that preserve tables, formulas and images. Each chunk then gets a vector for semantic search, and all data plus audit metadata is stored consistently in PostgreSQL.

### 10.2 Stage sequence

Every document moves through:

```
PENDING → LOADED → PREPROCESSED → CHUNKED → EMBEDDED → STORED → VERIFIED
```

Each stage attempt is recorded in `pipeline_stage_runs` (status, timing, input/output refs, counts, errors, JSON details). Latest stage is stored in `pipeline_stages`. Local mirror: `data/processed/checkpoints/pipeline_stages.json`.

### 10.3 Sub-steps in detail

#### A. Load documents (`document_loader.py`, `metadata.py`)

- Reads Stage-2 JSON packets in catalogue order, filtering by scope/limit/ids.
- Normalizes metadata into a canonical dict and validates required fields (`doc_uid`, `title`, `lifecycle_status`, `year`) and recommended fields; missing values stay empty — nothing invented.
- If a circular row is missing in `circulars`, it is inserted from the packet before stage tracking.

#### B. PREPROCESSED — image extraction and markers (`image_tracking.py`, `cleaning.py`)

- Processes every image from the packet independently.
- Tries methods in order (`IMAGE_METHODS`, default `rapid_latex_ocr,vlm_gemini,context_only`):
  1. `rapid_latex_ocr` — local LaTeX OCR if installed; requires non-empty output and balanced braces.
  2. `vlm_gemini` — optional vision LLM (Gemini keys rotated, OpenRouter failover), limited per document by `IMAGE_MAX_VLM` (default 60).
  3. `context_only` — uses the Stage-2 context description; marked `OFFLINE_ONLY` because it is not a faithful transcription.
- Records every attempt; statuses are `OK`, `OFFLINE_ONLY` or `FAILED` (with reason).
- Wraps each image block in the Markdown with traceable markers:
  ```html
  <!-- IMAGE_START image_number="1" image_id="..." start="1" end="1" status="OK" -->
  ...original image block...
  > *Extracted content (method):*
  > ...
  <!-- IMAGE_END image_number="1" image_id="..." -->
  ```
- Applies conservative cleanup (`cleaning.py`): line endings, `&nbsp;`/NBSP, zero-width characters, trailing spaces, blank-line collapse. Wording is never altered.
- Saves enhanced Markdown to `data/processed/markdown_enhanced/<active|withdrawn>/<doc_uid>.md`.
- Replaces `image_extractions` rows for the document in PostgreSQL.
- Resume: skipped if enhanced Markdown exists and is non-empty (unless `--force`).

#### C. CHUNKED — token-based chunking (`chunking.py`)

**Tokenizer:** exact `BAAI/bge-m3` tokenizer at pinned revision; fallback to `tiktoken`; final fallback word/char heuristic.

**Step C1 — Split Markdown into atomic units:**

- `heading` (`#`–`######`)
- `prose` (paragraphs separated by blank lines)
- `table` (contiguous `|` lines)
- `formula` (`$$ ... $$` blocks)
- `image` (`IMAGE_START`…`IMAGE_END` blocks; image numbers recorded)

**Step C2 — Split oversized tables only:**

- If a table exceeds `CHUNK_MAX_TOKENS` (800), split by **data rows**, repeating header + separator in every part; each part is still a valid Markdown table and heading gets `(table part i/n)`.
- Non-standard tables (missing separator) stay intact. Formulas/images are never split here.

**Step C3 — Split oversized prose:**

- Prose above budget is split by line, then sentence boundaries; parts are packed under budget with heading `(part i/n)`.

**Step C4 — Final hard cap:**

- Any remaining non-formula/non-image unit above budget is split by line/sentence and finally by words. Guarantees no chunk body exceeds the token budget.

**Step C5 — Greedy packing with token-exact overlap:**

- Units are added while cumulative tokens stay ≤ `CHUNK_MAX_TOKENS` (800).
- When a unit would overflow, the current chunk is flushed.
- The next chunk starts with the tail of the previous chunk's **prose only**, exactly `CHUNK_OVERLAP_TOKENS` (140) tokens:
  `tokenizer.decode(tokenizer.encode(previous_prose)[-140:])`.
- Oversized atomic units become their own chunk.
- Chunk type: `table` (only tables), `formula` (only formulas), `prose` (only prose/headings or single kind), `mixed` (multiple kinds).
- Trailing prose chunks under `CHUNK_MIN_TOKENS` (40) are dropped when earlier chunks exist; non-prose chunks are kept. Chunks are renumbered `1..N`.
- Each chunk records: `chunk_id` (`<doc_uid>_chunk_0001`), `doc_uid`, `circular_id`, lifecycle, year, `chunk_index`, `section_heading`, `chunk_type`, `token_count`, `char_count`, `chunk_text`, `content_sha256`, `image_numbers`.

**Step C6 — Persist:**

- Writes `data/processed/chunks/<active|withdrawn>/<doc_uid>.jsonl`.
- Deletes old rows and inserts new rows into `circular_chunks` in one transaction.
- Resume: skipped if JSONL exists and non-empty (unless `--rechunk`/`--force`).

#### D. EMBEDDED — local BGE-M3 vectors (`embeddings.py`)

1. Model loads lazily once per process (`SentenceTransformer("BAAI/bge-m3", device=..., revision=...)`), guarded by locks.
2. Output dimension is checked against `EMBED_DIM` (1024); mismatch is a hard error — prevents mixing vector spaces.
3. Model revision commit hash is resolved and stored with every vector.
4. Cache lookup in SQLite (`data/processed/checkpoints/embedding_cache.sqlite`) using key:
   `<model>|rev=<revision>|dim=<dim>|<content_sha256>`.
   Cache hit skips inference.
5. Unique uncached texts are batched (default 16), encoded with L2 normalization (`EMBED_NORMALIZE=1`), checked for shape and finite values.
6. On batch failure, retries one chunk at a time and records per-chunk errors.
7. Vectors update `circular_chunks.embedding` plus provenance columns `embedding_model`, `embedding_dim`, `embedding_revision`, `embedded_at`.
8. Inference is serialized by a lock so multiple worker threads share one model process safely.
9. Resume: skipped only when DB embedding count ≥ chunk count (unless `--reembed`/`--rechunk`/`--force`).

#### E. STORED and stage ledger (`orchestrator.py`, `repository.py`)

- Confirms writes and records a `STORED` stage row.
- Per-document processing has its own PostgreSQL connection.
- `--workers N` runs N documents in parallel via threads; the embedding model is shared and serialized.
- One document failing never stops the batch; errors are logged and recorded.
- At startup, leftover `RUNNING` rows from a crashed process are marked `ABANDONED`.
- Safe schema migration: if the `vector` column dimension differs from `EMBED_DIM`, the column is rebuilt, stale vectors cleared and HNSW index recreated.

#### F. VERIFIED — 15 checks (`verification.py`)

| # | Check | What it proves |
| :--- | :--- | :--- |
| 1 | `documents_present` | every selected document exists in `circulars` |
| 2 | `no_orphan_chunks` | no chunk points to a missing document |
| 3 | `no_empty_chunks` | no blank chunk text |
| 4 | `unique_chunk_indices` | no duplicate `(doc_uid, chunk_index)` |
| 5 | `contiguous_chunk_indices` | indices run 1..N with no gaps |
| 6 | `chunk_metadata_present` | status and heading populated |
| 7 | `embeddings_present` | every chunk has an embedding |
| 8 | `embedding_dim_consistent` | every vector is 1024-d |
| 9 | `embedding_model_consistent` | every vector came from `BAAI/bge-m3` |
| 10 | `embedding_provenance_dim` | provenance dimension matches |
| 11 | `embedding_revision_recorded` | resolved revision stored |
| 12 | `embeddings_normalized` | vector norm within 0.01 of 1 |
| 13 | `image_boundaries_present` | image start/end boundary numbers present |
| 14 | `stage_counts_match` | stage counters match real row counts |
| 15 | `retrievable_by_circular_id` | chunks join to `circulars` with matching circular id |

Report is written to `data/processed/checkpoints/reports/storage_verification_<timestamp>.md`.

### 10.4 Commands

```powershell
# Start PostgreSQL first
docker start rbi-pgvector

# First validation batch (10 circulars; re-chunk + re-embed)
.\venv\Scripts\python.exe run_pipeline.py --scope both --limit 10 --rechunk --workers 4

# Re-embed only (keep chunks)
.\venv\Scripts\python.exe run_pipeline.py --scope both --limit 10 --reembed --workers 4

# Verify only (no processing)
.\venv\Scripts\python.exe run_pipeline.py --scope both --all --verify-only

# Specific circular IDs
.\venv\Scripts\python.exe run_pipeline.py --circular-ids 13744,13743 --rechunk

# Whole scoped corpus
.\venv\Scripts\python.exe run_pipeline.py --scope both --all --workers 4
```

### 10.5 Outputs and expected results

| Output | Location |
| :--- | :--- |
| Enhanced Markdown | `data/processed/markdown_enhanced/<active|withdrawn>/<doc_uid>.md` |
| Chunk JSONL | `data/processed/chunks/<active|withdrawn>/<doc_uid>.jsonl` |
| Vector cache | `data/processed/checkpoints/embedding_cache.sqlite` |
| Local stage file | `data/processed/checkpoints/pipeline_stages.json` |
| Verification report | `data/processed/checkpoints/reports/storage_verification_<timestamp>.md` |
| Log | `logs/pipeline.log` |
| DB rows | `circular_chunks`, `image_extractions`, `pipeline_stages`, `pipeline_stage_runs` |

Expected console summary:

```
=== PIPELINE SUMMARY === total=... ok=... failed=0 chunks=3510 embedded=3510 failed_images=0
Verification report: ...\storage_verification_<timestamp>.md
Overall verification: PASS
```

First embedding run downloads BGE-M3 (~2.2 GB) into the Hugging Face cache; later runs load locally. Embedding is CPU-heavy; re-runs over unchanged chunks use the cache.

### 10.6 How to verify Stage 3

```powershell
# Latest verification report
Get-ChildItem data\processed\checkpoints\reports\storage_verification_*.md |
  Sort-Object LastWriteTime -Descending | Select-Object -First 1 | Get-Content

# Stage history
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT stage, status, COUNT(*), ROUND(AVG(duration_ms)) AS avg_ms FROM pipeline_stage_runs GROUP BY 1,2 ORDER BY 1,2;"

# Chunk and embedding counts
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT COUNT(*) AS chunks, COUNT(embedding) AS embedded FROM circular_chunks;"

# Provenance check
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT embedding_model, embedding_dim, COUNT(*) FROM circular_chunks GROUP BY 1,2;"

# Chunk size range
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT MIN(token_count), ROUND(AVG(token_count)), MAX(token_count) FROM circular_chunks;"
```

Expected: latest report says `PASS`, all 15 checks pass, every chunk has an embedding with model `BAAI/bge-m3` and dimension `1024`, max token count below 1024.

---

## 11. Stage 4 — Retrieval and reranking

Entry point: `run_retrieval.py`  
Modules: `src/retrieval/`

### 11.1 What it does and why

Given a user question, retrieval finds the most relevant **ACTIVE** circular chunks to use as evidence. It uses no API keys and never modifies the database. It combines three search signals, fuses ranks, reranks with a local cross-encoder, and validates document identity.

### 11.2 Rules and guarantees

- Scope is hard-coded to **ACTIVE circulars only** (SQL filters on both `circulars.lifecycle_status` and `circular_chunks.lifecycle_status`).
- **WITHDRAWN circulars are never returned, sent to the answer layer or cited.**
- Query is embedded with the **same BGE-M3 model, revision and dimension** as stored chunks; engine refuses to start on provenance mismatch.
- No API keys or network calls at query time.
- Duplicate circular IDs are limited (max 2 chunks per circular) to avoid one document dominating.
- Exact quoted circular IDs / RBI reference numbers are resolved deterministically and exempt from a low rerank score (because a circular body rarely repeats its own ID).
- Identity validation compares ACTIVE and WITHDRAWN twins sharing a circular ID (read-only); 61 pairs are classified `same_circular`, 0 anomalies at last audit.

### 11.3 Step-by-step retrieval flow

1. **Extract structured keys** from the question (circular IDs like `12836`; references like `RBI/2024-2025/101`).
2. **Embed the question** with local BGE-M3.
3. **Candidate generation (all ACTIVE-only):**
   - Vector search: cosine similarity over embeddings, top 50.
   - Full-text search: distinctive English lexemes (document-frequency filtered) searched in `tsv` with GIN, ranked by IDF-weighted coverage, top 50.
   - Structured lookup: exact circular ID or normalized reference match; injects matched document chunks.
4. **RRF fusion** (`k=60`) with an extra boost for structured matches.
5. **Diversify + rerank:** up to 12 candidates (max 3 per circular) are scored by local `BAAI/bge-reranker-base` cross-encoder on title + section heading + first 1,000 characters; scores normalized 0..1.
6. **Selection:** drop below `RETRIEVAL_MIN_RERANK_SCORE` (0.10; structured exempt), max 2 chunks per circular, drop duplicate hashes, avoid adjacent overlapping chunks, final top 6 (`RETRIEVAL_FINAL_K`).
7. **Identity validation** attached to each evidence item.
8. **Output** includes `found`, `confidence`, `strength` (`strong` ≥ 0.50, `moderate`, `weak`), `scope`, `keys`, `warnings`, `evidence[]` with metadata/scores/identity/text, and `stats` with branch counts and latency.

`format_context(result)` turns evidence into the numbered block passed to the answer model:

```
[1] circular_id=12776 | reference=RBI/2024-2025/111 | title=... | section=... | chunk=active_12776_chunk_0001
<chunk text>
```

### 11.4 Commands

```powershell
# Ask a question (human-readable evidence)
.\venv\Scripts\python.exe run_retrieval.py ask "What is the Liquidity Adjustment Facility rate?"

# Same as JSON (useful for debugging/integration)
.\venv\Scripts\python.exe run_retrieval.py ask "What is the Liquidity Adjustment Facility rate?" --json

# Compare without reranker
.\venv\Scripts\python.exe run_retrieval.py ask "..." --no-rerank

# Show more text and the answer-layer context block
.\venv\Scripts\python.exe run_retrieval.py ask "..." --show-text 1500 --context

# Explicit circular ID / reference lookups
.\venv\Scripts\python.exe run_retrieval.py ask "What does circular 12836 say?"
.\venv\Scripts\python.exe run_retrieval.py ask "Summary of RBI/2024-2025/101"

# Read-only ACTIVE vs WITHDRAWN identity audit (optional report)
.\venv\Scripts\python.exe run_retrieval.py audit-identity --save

# Evaluate on the starter QA set
.\venv\Scripts\python.exe run_retrieval.py evaluate --qa evaluation/qa_set.csv --top-k 5
```

### 11.5 Outputs and verification

- Console prints `FOUND` / `NOT FOUND`, confidence, strength, stats, evidence chunks, scores, identity notes.
- JSON result is printed with `--json`.
- Evaluation writes `data/processed/checkpoints/reports/retrieval_eval_<timestamp>.md` and `.csv`.
- Identity audit with `--save` writes a report in the same reports folder.

**Quick checks:**

```powershell
# Should return evidence from ACTIVE circular(s) for a known topic
.\venv\Scripts\python.exe run_retrieval.py ask "What is the Liquidity Adjustment Facility rate?" --json

# An unanswerable question should show no/weak evidence
.\venv\Scripts\python.exe run_retrieval.py ask "What is today's BSE Sensex closing level?"
```

Expected: known question shows `scope: "ACTIVE"`, evidence with `circular_id`, `chunk_id`, `section_heading`, scores and identity; unrelated market question yields no evidence / `found=false`.

---

## 12. Stage 5 — Batch answer generation

Entry point: `run_answer_generation.py`  
This standalone script processes a CSV of questions with Gemini and saves every full answer record. The **UI** (Stage 6) reuses the same prompt and validation logic and adds local Ollama support.

### 12.1 What it does

1. Reads a question CSV (default `test_question-21.csv`), in file order.
2. For each question, runs local retrieval + reranker (ACTIVE-only).
3. Optionally enriches evidence with table Markdown from `circular_tables` when a retrieved chunk contains a `<!-- TABLE: <id> -->` marker but not the table body.
4. Calls Gemini with a strict grounded prompt using `GEMINI_KEYS` in rotation.
5. Parses the JSON response `{answer_status, answer, citations[]}`.
6. Validates every citation against the retrieved evidence (`chunk_id`, `circular_id`, reference, section).
7. Appends one full record to `<model>_answers.jsonl` and one flat row to `<model>_answers_summary.csv` immediately after each question; resumes by skipping completed/blocked questions and retrying failed ones.

### 12.2 Prompt and refusal rules

- Answer **only** from the supplied ACTIVE evidence block.
- If evidence is weak/missing, set `answer_status = "insufficient_evidence"` and briefly say what is missing; do not guess.
- Copy numbers, dates, units, IDs, chunk IDs and section headings exactly.
- Cite every relied-on evidence item with `evidence_number`, `circular_id`, `reference`, `chunk_id`, `section`, optional `quote`.
- If retrieval returns no evidence, no API call is made; an explicit refusal is saved.

### 12.3 Outputs

| File | Contents |
| :--- | :--- |
| `data/processed/answer_generation/<model>_answers.jsonl` | One full JSON record per attempt: question, config, retrieval evidence, context, prompt hashes, answer, citations, validation, generation metadata, timings, errors. |
| `data/processed/answer_generation/<model>_answers_summary.csv` | Flat summary: question, status, answer, citation counts, retrieved IDs, confidence, model, timings, errors. |

Current file: `data/processed/answer_generation/gemini-2.5-flash_answers.jsonl` has **11 completed records** (`Q001`–`Q011`), all `answer_status=answered` and `generation_status=completed`.

### 12.4 Commands

```powershell
# Process the whole CSV; safe to re-run to resume
.\venv\Scripts\python.exe run_answer_generation.py

# Small pilot
.\venv\Scripts\python.exe run_answer_generation.py --limit 5

# Start from a specific Question_ID
.\venv\Scripts\python.exe run_answer_generation.py --start-id Q011 --limit 1

# Choose Gemini model / disable reranker / disable table enrichment
.\venv\Scripts\python.exe run_answer_generation.py --model gemini-2.5-flash --no-rerank --no-table-enrichment

# Only rows marked Active in the CSV
.\venv\Scripts\python.exe run_answer_generation.py --active-only --limit 10
```

Key flags: `--input`, `--output`, `--model`, `--temperature`, `--max-output-tokens`, `--top-k`, `--no-rerank`, `--no-table-enrichment`, `--limit`, `--start-id`, `--active-only`, `--skip-failed`, `--max-consecutive-failures`, `--key-cooldown-seconds`, `--verbose`.

### 12.5 Verify the batch results

```powershell
# Count and status breakdown
.\venv\Scripts\python.exe -c "import json,collections; rows=[json.loads(l) for l in open('data/processed/answer_generation/gemini-2.5-flash_answers.jsonl',encoding='utf-8') if l.strip()]; print(len(rows)); print(collections.Counter((r['generation_status'],r['answer_status']) for r in rows))"

# Show one answer with citations
.\venv\Scripts\python.exe -c "import json; r=json.loads(open('data/processed/answer_generation/gemini-2.5-flash_answers.jsonl',encoding='utf-8').readline()); print(r['question']); print(r['answer'][:300]); print(r['citations'][:1])"

# Summary CSV quick check
Import-Csv data\processed\answer_generation\gemini-2.5-flash_answers_summary.csv |
  Select-Object question_id, answer_status, model, total_ms | Format-Table -AutoSize
```

Expected: all completed rows have non-empty `answer`; `citations_valid` matches `citations_provided` for answered questions; failures (if any) are visible with `failure_stage` and `error`.

---

## 13. Stage 6 — ChatGPT-style UI

A local web UI is implemented in `ui/` and started by `run_ui.py`. It does **not** modify existing code or tables; it adds two chat tables and reuses the existing retrieval and answer-generation logic.

### 13.1 What the UI does

- Presents a ChatGPT-style layout: conversations sidebar, chat thread, message composer, welcome screen with example questions.
- Lets the user choose the **answer model** from:
  - **Gemini API** models (if `GEMINI_KEYS` are configured): default `gemini-2.5-flash`, plus `gemini-2.5-pro`.
  - **Local (Ollama)** models installed on the machine; `qwen2.5:7b` is marked recommended. Current list shows `qwen2.5:7b`, `llama3.1:8b`, `mistral:7b` (coding/medical models hidden by default).
- Runs local retrieval + table enrichment for every question (ACTIVE-only).
- Generates a grounded answer with strict JSON and citation validation.
- Displays:
  - Status badge (`Answered`, `Insufficient evidence`, `Error`, `Blocked`)
  - Answer text (Markdown rendered safely)
  - Citations cards with circular ID, reference, section, chunk ID, quote and validation state
  - Collapsible evidence viewer with scores and chunk text
  - Retrieval timing and confidence
- Saves every conversation and every message in PostgreSQL:
  - `chat_conversations` (title, timestamps, last provider/model, metadata)
  - `chat_messages` (role, content, provider, model, answer status, generation status, citations, evidence, retrieval/generation metadata, error, latency)
- Auto-imports existing batch answers from `data/processed/answer_generation/*_answers.jsonl` on first startup (and via the **Import existing answers** button), so the previously generated 11 answers appear in the sidebar immediately.
- Sidebar shows service status: database connectivity, retrieval model warm-up, and Ollama availability.
- `New chat`, conversation history, delete conversation, copy answer, model selection persisted in browser `localStorage`.

### 13.2 UI files

| File | Purpose |
| :--- | :--- |
| `run_ui.py` | CLI launcher: `--host` and `--port`. |
| `ui/config.py` | UI configuration from environment. |
| `ui/schema.sql` | Creates `chat_conversations`, `chat_messages`, indexes. |
| `ui/store.py` | DB persistence + JSONL import. |
| `ui/answer_service.py` | Retrieval + Gemini/Ollama generation + citation validation. |
| `ui/server.py` | Standard-library HTTP server + REST API + static files. |
| `ui/static/index.html` | Page structure. |
| `ui/static/styles.css` | Styling (responsive, light/dark auto). |
| `ui/static/app.js` | Frontend behavior. |

### 13.3 Before starting the UI

1. PostgreSQL container running: `docker start rbi-pgvector`
2. `.env` configured (PostgreSQL credentials; `GEMINI_KEYS` for Gemini)
3. (Optional for local models) Ollama running and a model installed:
   ```powershell
   ollama serve
   ollama list
   ollama pull qwen2.5:7b   # only if missing
   ```
4. Port 8000 (or chosen port) free.

### 13.4 Start the UI

```powershell
.\venv\Scripts\python.exe run_ui.py
```

Optional flags:

```powershell
.\venv\Scripts\python.exe run_ui.py --port 8000
.\venv\Scripts\python.exe run_ui.py --host 0.0.0.0 --port 8000
```

Expected startup output:

```
RBI Circulars Chat UI starting...
Database chat tables are ready.
Imported 11 existing answer(s) from data/processed/answer_generation into the database.
Gemini keys      : 7 configured
Local (Ollama)   : available
Recommended local: qwen2.5:7b
Open in browser  : http://127.0.0.1:8000
Press Ctrl+C to stop.
```

Open **http://127.0.0.1:8000** in a browser. First retrieval query may take ~40–60 seconds while local embedding and reranker models load in the background (the sidebar shows `Retrieval: warming models…` then `ready`).

Stop the server with `Ctrl+C`.

### 13.5 Using the UI

1. **Choose a model** in the top-right dropdown (`Gemini API` or `Local (Ollama)`). The hint line shows readiness (keys configured, Ollama status).
2. **Type a question** in the bottom box and press Enter (Shift+Enter adds a new line) or click **Send**.
3. Wait while the assistant retrieves evidence, reranks and generates. Local models on CPU are slower (tens of seconds to a few minutes).
4. Read the answer; review **Citations** and expand **Evidence** to inspect the exact chunks and scores.
5. The conversation appears in the sidebar; click any conversation to reopen it, or use **New chat**.
6. Existing imported chats titled `Q001 · ...` etc. are visible and open in read-only viewer (they are normal chats; you can continue them or delete).
7. The UI status footer shows Database, Retrieval and Ollama readiness; use refresh icons if the DB/Ollama was started after the UI.

### 13.6 Where UI answers are saved and how to verify

**Tables**

```powershell
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT conversation_id, title, last_provider, last_model, updated_at FROM chat_conversations ORDER BY updated_at DESC LIMIT 10;"

docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT role, COUNT(*) FROM chat_messages GROUP BY 1;"

docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT conversation_id, role, answer_status, provider, model, LEFT(content, 120) AS content_preview FROM chat_messages ORDER BY seq DESC LIMIT 8;"

# Newest answered message with citations
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT content, citations, provider, model, latency_ms FROM chat_messages WHERE role='assistant' ORDER BY seq DESC LIMIT 1;"
```

**API checks** (while UI server is running):

```powershell
# Health: DB, retrieval warm-up, Gemini keys, Ollama
Invoke-RestMethod http://127.0.0.1:8000/api/health | ConvertTo-Json -Depth 4

# Available models
Invoke-RestMethod http://127.0.0.1:8000/api/models | ConvertTo-Json -Depth 4

# Conversation list
Invoke-RestMethod http://127.0.0.1:8000/api/conversations | ConvertTo-Json -Depth 3

# Send a chat request and save it
$body = @{ question = "What does circular 12776 say?"; provider = "gemini"; model = "gemini-2.5-flash" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/chat -ContentType "application/json" -Body $body | ConvertTo-Json -Depth 5

# Same with local Ollama model
$body = @{ question = "What does circular 12776 say?"; provider = "local"; model = "qwen2.5:7b" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/chat -ContentType "application/json" -Body $body | ConvertTo-Json -Depth 5

# Re-run import (idempotent; skips already imported chats)
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/import-existing -ContentType "application/json" -Body "{}" | ConvertTo-Json -Depth 4
```

**What to expect**

- `POST /api/chat` response includes `conversation`, all `messages`, the `answer` object and `saved: true`.
- Answer object contains `answer_status`, `answer`, `citations` (with `valid`), `evidence`, `retrieval_meta`, `generation_meta`, `timings`.
- After a successful chat, `chat_conversations` increases by 1 (for a new chat) and `chat_messages` increases by 2 (user + assistant). Continuing an existing `conversation_id` adds 2 messages to that conversation.
- Imported existing answers show `metadata.source = "answer_generation_jsonl"`; new UI chats show `metadata.source = "ui_chat"`.

### 13.7 UI HTTP API reference

| Method | Path | Description |
| :--- | :--- | :--- |
| GET | `/` | Serves the chat UI HTML. |
| GET | `/static/<file>` | Serves CSS/JS assets. |
| GET | `/api/health` | DB status, conversation count, retrieval warm-up state, Gemini key count, Ollama status, answer files list. |
| GET | `/api/models` | Gemini and local model lists with availability and recommendation. |
| GET | `/api/conversations` | Conversation list for the sidebar (most recent first). |
| GET | `/api/conversations/<id>` | One conversation and all its messages. |
| DELETE | `/api/conversations/<id>` | Deletes a conversation and its messages (cascade). |
| POST | `/api/chat` | Body: `{question, provider, model, conversation_id?}`. Runs retrieval + answer generation and saves both messages. |
| POST | `/api/import-existing` | Imports new records from `data/processed/answer_generation/*_answers.jsonl`; skips ones already imported. |

### 13.8 How local (Ollama) generation works in the UI

- Sends the same grounded system prompt and evidence block used by the batch script to Ollama `POST /api/chat`.
- Uses `stream: false`, temperature `0.0`, fixed seed `42`, `num_ctx` (default 12,288) and `num_predict` (default 4,096), plus a JSON schema for structured output (retries with plain JSON mode if the model rejects schema).
- Parses the JSON answer, normalizes status/text/citations with the same functions as the batch script, validates citations against retrieved evidence, and stores the result.
- Local requests are serialized so the model is not overloaded; the first request includes model load time (~10–60s depending on hardware). On CPU, a full answer may take 1–3 minutes.
- If Ollama is not running or the model is missing, the error is shown clearly in the chat and saved as an error message; other providers remain usable.

### 13.9 Importing previously generated answers

- On every startup, the server scans `data/processed/answer_generation/*_answers.jsonl`.
- For each file, it keeps the latest record per `Question_ID` and imports it as a conversation containing:
  - the original question as the user message
  - the saved answer as the assistant message
  - citations, evidence, retrieval metadata, generation metadata, timings and error status
- Already-imported records are skipped based on a source key stored in `chat_conversations.metadata` (idempotent).
- The sidebar button **Import existing answers** triggers the same import on demand.
- Current file has 11 completed answers; after first UI start, all 11 are visible in the sidebar and saved in `chat_conversations` / `chat_messages`.

---

## 14. Database schema and relationships

All tables live in PostgreSQL database `rbi_circulars`.

### 14.1 Pre-vector tables (created by `src/preprocessing/schema.sql`)

| Table | Purpose | Key columns |
| :--- | :--- | :--- |
| `circulars` | One row per document; source of truth for metadata and clean Markdown. | `doc_uid` PK, `circular_id`, `lifecycle_status` (`ACTIVE`/`WITHDRAWN`), `year`, `title`, `department`, `source_url`, `pdf_url`, `source_strategy`, `has_images`, `image_count`, `has_tables`, `table_count`, `has_complex_tables`, `clean_markdown`, `content_sha256`, `processed_at`. |
| `circular_images` | Images discovered in preprocessing. | `image_id` PK, `doc_uid` FK, `local_path`, `width_px`, `height_px`, `anchor_marker`, `preceding_context`, `following_context`, `agent_status`. |
| `circular_tables` | Tables discovered in preprocessing. | `table_id` PK, `doc_uid` FK, `is_complex_merged`, `extraction_method`, `table_markdown`, `table_html`, `table_json` JSONB, `agent_summary`. |
| `preprocessing_checkpoints` | Stage-2 persistence status. | `doc_uid` PK/FK, `status`, `content_sha256`, `duration_seconds`, `updated_at`. |
| Views | Convenience filters. | `active_notifications_preprocessed`, `withdrawn_circulars_preprocessed`. |

### 14.2 Post-vector tables (created by `src/pipeline/schema.sql`)

| Table | Purpose | Key columns |
| :--- | :--- | :--- |
| `circular_chunks` | Searchable chunks + embeddings + provenance. | `chunk_id` PK, `doc_uid` FK, `circular_id`, `lifecycle_status`, `year`, `chunk_index`, `section_heading`, `chunk_type`, `token_count`, `char_count`, `chunk_text`, `metadata` JSONB, `image_numbers` JSONB, `content_sha256`, `embedding vector(1024)`, `embedding_model`, `embedding_dim`, `embedding_revision`, `embedded_at`, generated `tsv`, unique `(doc_uid, chunk_index)`. Indexes: GIN on `tsv`, HNSW on `embedding` with cosine ops, plus doc/circular/status indexes. |
| `image_extractions` | Per-image extraction attempts/status/boundaries. | `extraction_id` PK, `doc_uid` FK, `image_id`, `image_number`, `image_start_image_number`, `image_end_image_number`, `source_type`, `local_path`, `method_used`, `methods_attempted` JSONB, `status` (`OK`/`OFFLINE_ONLY`/`FAILED`), `failure_reason`, `extracted_text`, `anchor_marker`. |
| `pipeline_stages` | Latest stage per document. | `doc_uid` PK/FK, `stage`, `chunk_count`, `embedding_count`, `images_ok`, `images_failed`, `error_message`, `updated_at`. |
| `pipeline_stage_runs` | Every stage attempt. | `run_id` BIGSERIAL PK, `doc_uid` FK, `stage`, `status`, `started_at`, `finished_at`, `duration_ms`, `input_ref`, `output_ref`, `records_in`, `records_out`, `error_message`, `details` JSONB. |

### 14.3 Chat UI tables (created by `ui/schema.sql`)

| Table | Purpose | Key columns |
| :--- | :--- | :--- |
| `chat_conversations` | One row per chat. | `conversation_id` PK, `title`, `created_at`, `updated_at`, `last_provider`, `last_model`, `metadata` JSONB (includes `source`, and for imports `source_key`, `source_file`, `question_id`). |
| `chat_messages` | Every user and assistant message. | `seq` BIGSERIAL (ordering), `message_id` PK, `conversation_id` FK cascade, `role` (`user`/`assistant`), `content`, `provider`, `model`, `answer_status`, `generation_status`, `citations` JSONB, `evidence` JSONB, `retrieval_meta` JSONB, `generation_meta` JSONB, `error`, `latency_ms`, `metadata` JSONB, `created_at`. |

### 14.4 Relationships

```
circulars (doc_uid) 1 ─── N circular_chunks      (ON DELETE CASCADE)
circulars (doc_uid) 1 ─── N circular_images
circulars (doc_uid) 1 ─── N circular_tables
circulars (doc_uid) 1 ─── N image_extractions
circulars (doc_uid) 1 ─── 1 pipeline_stages
circulars (doc_uid) 1 ─── N pipeline_stage_runs
circulars (doc_uid) 1 ─── 1 preprocessing_checkpoints

chat_conversations (conversation_id) 1 ─── N chat_messages (ON DELETE CASCADE)
```

### 14.5 Useful inspection commands

```powershell
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "\dt"
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT COUNT(*) FROM circulars;"
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT COUNT(*) FROM circular_chunks;"
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT COUNT(*) FROM chat_conversations; SELECT COUNT(*) FROM chat_messages;"
```

---

## 15. Configuration reference (`.env`)

All important knobs live in `.env` at the project root. Defaults are also defined in code so missing optional values do not break the pipeline.

**Essential settings**

- PostgreSQL: `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, `PGPASSWORD`, or `DATABASE_URL`.
- Embeddings: `EMBED_PROVIDER=local`, `EMBEDDING_MODEL=BAAI/bge-m3`, `EMBEDDING_REVISION=5617a9f61b028005a4858fdac845db406aefb181`, `EMBED_DIM=1024`.
- Chunking: `CHUNK_MAX_TOKENS=800`, `CHUNK_OVERLAP_TOKENS=140`, `CHUNK_MIN_TOKENS=40`, `TOKENIZER_NAME=BAAI/bge-m3`, `TOKENIZER_REVISION=<same hash>`.
- Answer keys: `GEMINI_KEYS` (comma-separated) for Gemini; optional `API_KEYS` for OpenRouter failover/VLM.
- Local answers: `OLLAMA_BASE_URL`, `OLLAMA_ANSWER_MODEL=qwen2.5:7b` (optional; defaults work).
- UI: `UI_HOST=127.0.0.1`, `UI_PORT=8000` (optional; CLI flags override).

**Important:** never print or commit `.env`. The code never writes key values to logs; batch answer records only store key aliases like `gemini_key_1`.

---

## 16. Commands cheat sheet

```powershell
# ── Setup ────────────────────────────────────────────────────────────────
docker start rbi-pgvector
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe -m pip install -r requirements-preprocess.txt

# ── Stage 1: raw ingestion ───────────────────────────────────────────────
.\venv\Scripts\python.exe ingest_notifications.py --limit 5
.\venv\Scripts\python.exe ingest_notifications.py --years 2025,2026 --workers 2 --delay 0.3
.\venv\Scripts\python.exe extract_withdrawn_circulars.py
.\venv\Scripts\python.exe scrape_circular_details.py
.\venv\Scripts\python.exe download_all_contents.py

# ── Stage 2: preprocessing ───────────────────────────────────────────────
.\venv\Scripts\python.exe run_preprocessing.py --sample-suite --load-pg
.\venv\Scripts\python.exe run_preprocessing.py --all --load-pg

# ── Stage 3: chunking + embeddings + storage ─────────────────────────────
.\venv\Scripts\python.exe run_pipeline.py --scope both --limit 10 --rechunk --workers 4
.\venv\Scripts\python.exe run_pipeline.py --scope both --all --verify-only
.\venv\Scripts\python.exe run_pipeline.py --scope both --all --workers 4

# ── Stage 4: retrieval ───────────────────────────────────────────────────
.\venv\Scripts\python.exe run_retrieval.py ask "What is the Liquidity Adjustment Facility rate?"
.\venv\Scripts\python.exe run_retrieval.py ask "..." --json
.\venv\Scripts\python.exe run_retrieval.py audit-identity --save
.\venv\Scripts\python.exe run_retrieval.py evaluate --qa evaluation/qa_set.csv --top-k 5

# ── Stage 5: batch answers (Gemini) ──────────────────────────────────────
.\venv\Scripts\python.exe run_answer_generation.py --limit 10
.\venv\Scripts\python.exe run_answer_generation.py

# ── Stage 6: chat UI ─────────────────────────────────────────────────────
ollama serve            # if using local models
ollama list
.\venv\Scripts\python.exe run_ui.py
# open http://127.0.0.1:8000
```

---

## 17. Verification and cross-check playbook

Use these checks after each stage to confirm success.

### 17.1 Environment checks

```powershell
.\venv\Scripts\python.exe --version                    # Python 3.12.x
docker ps | Select-String rbi-pgvector                 # container Up
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT 1;"  # DB reachable
.\venv\Scripts\python.exe -c "from src.pipeline.config import EMBED, CHUNK; print(EMBED.model, EMBED.dim, CHUNK.max_tokens, CHUNK.overlap_tokens)"
```

### 17.2 Stage 1 checks

```powershell
(Get-ChildItem data\notifications\html\*.html).Count
(Get-ChildItem data\notifications\pdfs\*.pdf).Count
(Get-ChildItem data\html\*.html -ErrorAction SilentlyContinue).Count
(Get-ChildItem data\pdfs\*.pdf -ErrorAction SilentlyContinue).Count
.\venv\Scripts\python.exe -c "import json; print(len(json.load(open('data/active_notifications.json',encoding='utf-8'))))"
.\venv\Scripts\python.exe -c "import json; print(len(json.load(open('data/all_withdrawn_circulars.json',encoding='utf-8'))))"
```

### 17.3 Stage 2 checks

```powershell
(Get-ChildItem data\processed\markdown\active\*.md).Count
(Get-ChildItem data\processed\json\active\*.json).Count
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT lifecycle_status, COUNT(*) FROM circulars GROUP BY 1;"
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT COUNT(*) FROM circular_images; SELECT COUNT(*) FROM circular_tables;"
Get-Content data\processed\checkpoints\preprocess_checkpoint.json -TotalCount 30
```

### 17.4 Stage 3 checks

```powershell
Get-ChildItem data\processed\checkpoints\reports\storage_verification_*.md |
  Sort-Object LastWriteTime -Descending | Select-Object -First 1 | Get-Content
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT COUNT(*) AS chunks, COUNT(embedding) AS embedded FROM circular_chunks;"
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT embedding_model, embedding_dim, COUNT(*) FROM circular_chunks GROUP BY 1,2;"
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT status, COUNT(*) FROM pipeline_stage_runs GROUP BY 1;"
```

Expected: latest report overall `PASS`, all 15 checks pass, `chunks = embedded`, model `BAAI/bge-m3`, dim `1024`, no chunk over 1024 tokens.

### 17.5 Stage 4 checks

```powershell
.\venv\Scripts\python.exe run_retrieval.py ask "What is the Liquidity Adjustment Facility rate?" --json
.\venv\Scripts\python.exe run_retrieval.py ask "What is today's BSE Sensex closing level?" --json
.\venv\Scripts\python.exe run_retrieval.py audit-identity
```

Expected: first shows `scope: "ACTIVE"`, evidence with citations/scores; second returns no/weak evidence; audit shows 0 anomalies.

### 17.6 Stage 5 checks

```powershell
.\venv\Scripts\python.exe -c "import json,collections; p='data/processed/answer_generation/gemini-2.5-flash_answers.jsonl'; rows=[json.loads(l) for l in open(p,encoding='utf-8') if l.strip()]; print('records',len(rows)); print(collections.Counter((r['generation_status'],r['answer_status']) for r in rows)); print('ids',[r['question_id'] for r in rows])"
Import-Csv data\processed\answer_generation\gemini-2.5-flash_answers_summary.csv |
  Select-Object question_id, answer_status, citations_provided, citations_valid, model, total_ms | Format-Table -AutoSize
```

Expected: 11 completed/answered records (`Q001`–`Q011`); citations valid for answered questions; summary CSV rows match JSONL.

### 17.7 Stage 6 (UI and DB persistence) checks

```powershell
# Start UI in one terminal
.\venv\Scripts\python.exe run_ui.py

# In another terminal
Invoke-RestMethod http://127.0.0.1:8000/api/health | ConvertTo-Json -Depth 4
Invoke-RestMethod http://127.0.0.1:8000/api/models | ConvertTo-Json -Depth 4
Invoke-RestMethod http://127.0.0.1:8000/api/conversations | ConvertTo-Json -Depth 3

# DB check after asking a question in the UI or via API
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT COUNT(*) AS conversations FROM chat_conversations; SELECT COUNT(*) AS messages FROM chat_messages;"
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT role, COUNT(*) FROM chat_messages GROUP BY 1 ORDER BY 1;"
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT conversation_id, title, last_provider, last_model, updated_at FROM chat_conversations ORDER BY updated_at DESC LIMIT 5;"
```

Expected after first start: `chat_conversations = 11` existing imported answers, `chat_messages = 22` (user + assistant each). After one new question: conversations +1, messages +2. Every assistant message has `content`, `answer_status`, `provider`, `model`, and citations/evidence JSON.

---

## 18. Troubleshooting

| Symptom | Likely cause | Fix |
| :--- | :--- | :--- |
| `psycopg2.OperationalError` / connection refused | PostgreSQL container stopped or wrong port | `docker start rbi-pgvector`; confirm `PGPORT=5433` in `.env` (or the port mapped in Docker). |
| UI `Database: unavailable` | DB not running / `.env` credentials wrong | Start container; check `docker ps`; verify `.env`; restart UI. |
| `ModuleNotFoundError: torch` / `sentence_transformers` | Dependencies missing | Install CPU torch wheel then `requirements-preprocess.txt` in `venv`. |
| First query very slow | Local models loading / CPU inference | Wait 40–60s for retrieval warm-up; sidebar shows `Retrieval: ready` when done. |
| `Embedding dimension mismatch` | `EMBED_DIM` does not match model output | For BGE-M3 set `EMBED_DIM=1024`; migration will reset/re-embed if changed. |
| Retrieval refuses to start: provenance mismatch | DB vectors from another model/dim/revision | Use same `EMBEDDING_MODEL/REVISION/EMBED_DIM` as when embedded, or re-embed with `run_pipeline.py --reembed`. |
| Model download slow / blocked | First-time Hugging Face download | Wait for first run; models cache under `~/.cache/huggingface`. |
| Gemini answer error `No Gemini API keys configured` | `GEMINI_KEYS` missing/empty | Add comma-separated key(s) to `.env`; restart UI (or switch to local model). |
| Gemini key errors / quota | Invalid key or rate limit | Code rotates keys and cools down; add another key or wait; check `.env` formatting. |
| UI shows Ollama offline | Ollama server not running | Run `ollama serve` or open Ollama app; click refresh models in UI. |
| `Ollama returned HTTP 404` | Model not installed | `ollama pull qwen2.5:7b` (or pick an installed model). |
| Local answer times out | Prompt/answer too long on CPU | Increase `OLLAMA_TIMEOUT_SECONDS`; reduce `RETRIEVAL_FINAL_K`; use a smaller model or Gemini. |
| Local model JSON parse error | Model produced malformed JSON | Retry, or choose `qwen2.5:7b` (recommended for JSON reliability); raw preview is returned in the error. |
| `Address already in use` on UI start | Port 8000 occupied | Run `.\venv\Scripts\python.exe run_ui.py --port 8010`. |
| Answer says `insufficient_evidence` | Retrieval found no strong ACTIVE evidence (or topic only exists in withdrawn circulars) | Rephrase using circular ID/reference; verify the circular is ACTIVE; this is the intended honest refusal behavior. |
| `pipeline_stages` count mismatch in verification | Interrupted processing or manual DB edit | Re-run the document with `--rechunk --workers` or full `--verify-only` to see details. |
| Existing answers not visible in UI | DB chat tables empty and import failed | Check `data/processed/answer_generation/*_answers.jsonl` exists; click **Import existing answers** or `POST /api/import-existing`; check UI logs for DB errors. |
| SQL queries fail with PowerShell quoting | PowerShell interprets quotes | Use single-line SQL in double quotes as shown, or `docker exec ... psql -c '...'` carefully. |

---

## 19. Design principles and scope boundaries

### 19.1 Design principles

- **Separation of concerns:** ingestion, preprocessing, chunking/embedding/storage, retrieval, answer generation and UI are independent packages with clear contracts (`CircularTask`, `PreprocessedDocument`, `DocumentRecord`, evidence dict, answer JSON).
- **Local and free by default:** embeddings (BGE-M3) and reranking (BGE reranker) run locally; no API key needed for Stage 4 and storage. Gemini is only used for final answer text (or Ollama is used locally).
- **Auditability:** raw files, Markdown, JSON packets, chunk JSONL, embedding cache, stage ledger, verification reports and full answer JSONL are all preserved.
- **Resumability:** checkpoints + artifacts + DB counts allow restarting long runs safely.
- **Safety and honesty:** ACTIVE-only retrieval; strict prompt grounding; required citations; deterministic refusal when evidence is missing; citation validation; provenance guards against mixed vectors.
- **Idempotency:** repeat runs replace per-document chunks/images/extractions instead of duplicating; answer and UI import skip already completed work.
- **Config over code:** chunk sizes, models, retrieval thresholds and UI/Ollama settings come from `.env` / environment.

### 19.2 Current scope boundaries

- **ACTIVE circulars only** for retrieval and answers; withdrawn circulars are archived/audited but never returned as current rules.
- The raw withdrawn catalogue contains 10,800 historical records, but only 2025–2026 scoped records were preprocessed; older withdrawn history is not ingested into pgvector yet.
- The UI is a **single-user local app** with no login/authentication and no server-side multi-user isolation.
- Each question is retrieved independently; there is no automatic conversation-history rewriting for follow-up questions (write self-contained questions, e.g. include the circular ID/topic).
- Gemini/OpenAI/OpenRouter keys are optional; image OCR/VLM enrichment and complex-table agent remain optional capabilities.

---

## 20. Related documents

- `docs/RETRIEVAL_GUIDE.md` — retrieval architecture, commands, thresholds and evaluation details.
- `docs/RETRIEVAL_RULES.md` — agreed retrieval and answer policy rules.
- `docs/DATABASE_STORAGE_GUIDE.md` — storage schema and database guide.
- `pipeline-18.md` — detailed documentation of ingestion + preprocessing + storage implementation as of 18 Dec 2026.
- `ingestion-18.md` — ingestion documentation.
- `imp-15-12.md` — BGE-M3 embedding and storage implementation notes.
- `SETUP_GUIDE.md` — longer beginner-friendly setup walkthrough.
- `preprocess-storage.md` — preprocessing/storage scope notes.
- `PROJECT_ISSUES_FINDINGS_LOG.md` — issues, findings and test log from earlier phases.
- `langchain-research.md` — research notes on framework choices.
- `evaluation/qa_set.csv` — starter question set for retrieval evaluation.

---

**End of README.** For day-to-day use: start PostgreSQL (`docker start rbi-pgvector`), ensure Ollama or `GEMINI_KEYS` is ready, then run `.\venv\Scripts\python.exe run_ui.py` and open `http://127.0.0.1:8000`.
