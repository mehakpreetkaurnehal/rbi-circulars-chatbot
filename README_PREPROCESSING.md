# RBI Circulars Modular Preprocessing & PostgreSQL Storage Guide

This guide explains the modular Stage 2 preprocessing pipeline built under `src/preprocessing/` and orchestrated by `run_preprocessing.py`. It processes:
- **Active Notifications having HTML** (Years 2025–2026)
- **Withdrawn Circulars strictly from Years 2025–2026**

---

## 1. Modular Architecture (Independent Stages)

Every step is isolated in its own module and communicates via standardized data packets (`CircularTask` -> `PreprocessedDocument` JSON + `.md`). Changing any single module leaves all other modules unaffected.

| Module | Single Responsibility | Independent Config / Contract |
| :--- | :--- | :--- |
| [`source_router.py`](file:///d:/rbi-circulars-chatbot/src/preprocessing/source_router.py) | Filters corpus to target scope & decides strategy (`HTML_PRIMARY`, `HTML_COVER_PLUS_PDF`, `METADATA_CARD`). | Uses `active_<id>` & `withdrawn_<id>` UIDs to avoid overlapping ID collisions. |
| [`image_extractor.py`](file:///d:/rbi-circulars-chatbot/src/preprocessing/image_extractor.py) | Filters out UI noise (`pdf.gif`, `<45x45px`, CSS watermarks), downloads content diagrams to `data/processed/images/...`, captures surrounding context, inserts `[[IMAGE_REF]]`. | Saves images separately mapped by circular ID. |
| [`table_extractor.py`](file:///d:/rbi-circulars-chatbot/src/preprocessing/table_extractor.py) | Ignores outer `class="td"` layout wrappers, converts flat tables to Markdown, unfolds merged (`rowspan`/`colspan`) cells on a 2D grid, inserts `[[TABLE_REF]]`. | Produces dual Markdown + HTML + `JSONB` payloads. |
| [`agent_router.py`](file:///d:/rbi-circulars-chatbot/src/preprocessing/agent_router.py) | Pluggable interface for Vision Agent (diagrams/formulas) and Table Reasoning Agent (merged tables). | Falls back cleanly to deterministic context capture if no `LLM_API_KEY` is set. |
| [`text_cleaner.py`](file:///d:/rbi-circulars-chatbot/src/preprocessing/text_cleaner.py) | Preserves original legal wording verbatim from HTML DOM (or PyMuPDF blocks for PDF-heavy Master Circulars). | Normalizes `\xa0` spaces while preserving paragraph breaks and hyperlinks. |
| [`markdown_assembler.py`](file:///d:/rbi-circulars-chatbot/src/preprocessing/markdown_assembler.py) | Resolves `[[TABLE_REF]]` & `[[IMAGE_REF]]` in-place, injects YAML frontmatter + Withdrawn banner, writes `.md` & `.json` atomically. | Human-inspectable Markdown files in `data/processed/markdown/`. |
| [`checkpoint.py`](file:///d:/rbi-circulars-chatbot/src/preprocessing/checkpoint.py) | Dual-sink logging (`logs/preprocessing.log` + stdout) & atomic checkpoints (`PREPROCESSED` -> `DB_SAVED`). | Enables instant resumption without re-processing completed items. |
| [`pg_loader.py`](file:///d:/rbi-circulars-chatbot/src/preprocessing/pg_loader.py) & [`schema.sql`](file:///d:/rbi-circulars-chatbot/src/preprocessing/schema.sql) | Connects via `.env`, creates database/tables, and performs transactional idempotent upserts into PostgreSQL. | Tables: `circulars`, `circular_images`, `circular_tables`, `preprocessing_checkpoints`. |

---

## 2. How to Connect PostgreSQL (`.env`)

1. Copy `.env.example` to `.env`:
   ```powershell
   Copy-Item .env.example .env
   ```
2. Edit `.env` with your local PostgreSQL 18 credentials (`PGUSER`, `PGPASSWORD`, `PGDATABASE`).
3. Run the 5-circular test suite with `--load-pg`:
   ```powershell
   .\venv\Scripts\python.exe run_preprocessing.py --sample-suite --load-pg
   ```
4. Once you inspect the `.md` files and PostgreSQL tables, process all scoped 2025–2026 circulars:
   ```powershell
   .\venv\Scripts\python.exe run_preprocessing.py --all --load-pg
   ```
