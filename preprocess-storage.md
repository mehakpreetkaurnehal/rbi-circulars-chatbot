# Preprocessing → Chunking → Embedding → PostgreSQL/pgvector Storage

**Project:** RBI Circular RAG — Storage Pipeline (Stages 1–8)
**Scope:** Takes the already-extracted RBI circular content and stores documents, metadata, images, chunks and embeddings in PostgreSQL + `pgvector`. **Stops at storage + verification** (no retrieval/reranking/answer generation).

This document explains the architecture, what is reused vs newly built, how to configure and run the pipeline, and how to verify and resume.

> **Update (15 Dec 2026) — superseded for the embedding/storage stage.**
> See **`imp-15-12.md`** for the current implementation. Key changes:
> embeddings are now **local `BAAI/bge-m3` (1024-d, MIT, no API keys)** instead of
> Gemini 768-d; chunk overlap is **140 tokens (~17.5%)** using the BGE-M3
> tokenizer; vectors carry model/dimension/revision provenance; every stage
> attempt is recorded in **`pipeline_stage_runs`**; and documents can be processed
> with a bounded worker pool (`--workers`). The Gemini references below are
> retained only as the optional image/remote fallback.

---

## 1. Overall Pipeline Architecture

```
Existing extraction outputs (Stage 2)
  data/processed/json/<active|withdrawn>/<doc_uid>.json   (packet: metadata + content refs + images + tables)
  data/processed/markdown/<active|withdrawn>/<doc_uid>.md  (clean extracted Markdown)
        │
        ▼
[1] DOCUMENT LOADER  (src/pipeline/document_loader.py)
        │  reads JSON packets in catalog order; selects by limit / circular-id / all
        ▼
[2] CLEANING         (src/pipeline/cleaning.py)
        │  whitespace / zero-width / entity normalisation (meaning preserved)
        ▼
[3] METADATA         (src/pipeline/metadata.py)
        │  canonical metadata + validation (never invents values)
        ▼
[4] IMAGE TRACKING   (src/pipeline/image_tracking.py)
        │  per-image independent extraction with method fallback;
        │  IMAGE_START / IMAGE_END boundary markers + status
        ▼
[5] CHUNKING         (src/pipeline/chunking.py)
        │  token-based, boundary-aware; tables/formulas/images kept atomic
        ▼
[6] EMBEDDINGS       (src/pipeline/embeddings.py)
        │  local BGE-M3 (1024-d), batched, validated, SQLite-cached
        ▼
[7] STORAGE          (src/pipeline/repository.py + db.py)
        │  documents, images, chunks, embeddings, stage status
        ▼
[8] VERIFICATION     (src/pipeline/verification.py)
        │  counts, relationships, dimensions, traceability
        ▼
   PostgreSQL + pgvector  (database: rbi_circulars)
```

---

## 2. Existing vs Newly Implemented Modules

### Reused (unchanged)
| Area | Module |
| :--- | :--- |
| Raw ingestion | `ingest_notifications.py`, `extract_withdrawn_circulars.py`, `download_all_contents.py`, `scrape_circular_details.py` |
| Extraction / preprocessing | `src/preprocessing/*` (`source_router`, `image_extractor`, `table_extractor`, `text_cleaner`, `markdown_assembler`, `agent_router`, `checkpoint`, `pg_loader`, `config`) |
| Pre-vector DB schema | `src/preprocessing/schema.sql` (`circulars`, `circular_images`, `circular_tables`, `preprocessing_checkpoints`) |
| Document pre-loading | `src/preprocessing/pg_loader.py` (also reused to auto-load a missing document row) |
| Experiments | `experiments/circular_13730/*` (kept intact for benchmarking/judging) |

### Newly created
| Module | Responsibility |
| :--- | :--- |
| `src/pipeline/__init__.py` | package marker |
| `src/pipeline/config.py` | paths, chunking/embedding/image config, stage list |
| `src/pipeline/db.py` | connection + applies both schemas (with runtime vector dim) |
| `src/pipeline/schema.sql` | new tables: `circular_chunks`, `image_extractions`, `pipeline_stages`, `pipeline_stage_runs` (+ embedding provenance) |
| `src/pipeline/logging_utils.py` | structured logging to `logs/pipeline.log` |
| `src/pipeline/document_loader.py` | loads JSON packets in catalog order |
| `src/pipeline/cleaning.py` | conservative text normalisation |
| `src/pipeline/metadata.py` | metadata assembly + validation |
| `src/pipeline/image_tracking.py` | image boundary markers + method fallback + status |
| `src/pipeline/llm_client.py` | Gemini/OpenRouter key rotation, vision + embedding calls (ported from experiments) |
| `src/pipeline/chunking.py` | token-based, boundary-aware chunker |
| `src/pipeline/embeddings.py` | batching, validation, caching |
| `src/pipeline/repository.py` | all SQL writes/reads |
| `src/pipeline/checkpoint.py` | per-circular stage checkpoint (JSON mirror) |
| `src/pipeline/verification.py` | storage quality checks + Markdown report |
| `src/pipeline/orchestrator.py` | per-circular pipeline with error isolation + resume |
| `run_pipeline.py` | CLI entry point |

---

## 3. Folder Structure

```
D:\rbi-circulars-chatbot\
├── run_pipeline.py                     # NEW: CLI orchestrator
├── preprocess-storage.md               # NEW: this document
├── src/
│   ├── preprocessing/                  # EXISTING: extraction (reused)
│   └── pipeline/                       # NEW: storage pipeline
│       ├── config.py  db.py  schema.sql
│       ├── document_loader.py  cleaning.py  metadata.py
│       ├── image_tracking.py  llm_client.py
│       ├── chunking.py  embeddings.py
│       ├── repository.py  checkpoint.py
│       ├── verification.py  orchestrator.py  logging_utils.py
└── data/processed/
    ├── json/                           # EXISTING: input packets
    ├── markdown/                       # EXISTING: input Markdown
    ├── markdown_enhanced/              # NEW: cleaned + image-marked Markdown
    ├── chunks/                         # NEW: per-document chunk JSONL
    ├── checkpoints/
    │   ├── preprocess_checkpoint.json  # EXISTING
    │   ├── pipeline_stages.json        # NEW: stage checkpoint
    │   ├── embedding_cache.json        # NEW: sha256 -> vector cache
    │   └── reports/                    # NEW: verification reports
    └── images/                         # EXISTING: extracted image files
```

---

## 4. Complete Processing Sequence

Per circular, the orchestrator runs (with resume support):

```
PENDING → LOADED → PREPROCESSED → CHUNKED → EMBEDDED → STORED → VERIFIED
```

1. **LOADED** — ensure the document row exists in `circulars` (auto-loaded from its JSON packet if missing), validate metadata.
2. **PREPROCESSED** — clean text; run image tracking (independent per image, method fallback); write `data/processed/markdown_enhanced/<doc_uid>.md`; store `image_extractions` rows.
3. **CHUNKED** — token-based chunking; write `data/processed/chunks/<doc_uid>.jsonl`; store `circular_chunks` rows (text + metadata, embedding NULL).
4. **EMBEDDED** — batch embeddings (cached/validated); fill `circular_chunks.embedding`.
5. **STORED** — stage marked stored.
6. **VERIFIED** — verification checks pass.

**Key ordering decisions:**
- The whole document is stored **before** chunking (documents are the stable source of truth).
- Chunking happens **after** the document is in the DB, and embeddings **after** chunking.
- Original input (`data/processed/markdown/...`) is preserved untouched; the cleaned+marked version is written to a separate `markdown_enhanced/` folder.

---

## 5. Metadata Fields and Their Sources

| Field | Source |
| :--- | :--- |
| `doc_uid` | preprocessing (`active_<id>` / `withdrawn_<id>`) |
| `circular_id` | RBI numeric id |
| `lifecycle_status` | ACTIVE / WITHDRAWN |
| `year`, `issue_date` | catalog |
| `title`, `department`, `addressed_to` | catalog |
| `circular_number`, `rbi_circular_no` | catalog |
| `source_url`, `pdf_url` | catalog |
| `document_name` | markdown file name |
| `pdf_page_count` | extraction metadata |
| `image_count`, `table_count` | extraction metadata |
| `content_sha256` | preprocessing |
| chunk `section_heading`, `chunk_type`, `token_count` | chunker |
| chunk `image_numbers` | image markers |

Missing values stay `NULL`/empty; the pipeline **never invents** metadata.

---

## 6. Image Extraction and Tracking Logic

- **Boundary numbers:** every image gets `image_start_image_number` and `image_end_image_number` (equal to its sequence number because images are processed independently).
- **Independent processing:** each image is handled separately; extracted content is attached to *that* image only.
- **Method fallback (config `IMAGE_METHODS`, default `rapid_latex_ocr,vlm_gemini,context_only`):**
  1. `rapid_latex_ocr` — compact formula OCR (if installed);
  2. `vlm_gemini` — Gemini 2.5 Flash transcription (LaTeX + tables) with key rotation;
  3. `context_only` — surrounding-text description (not a faithful transcription).
- **Statuses:** `OK` (faithful extraction), `OFFLINE_ONLY` (context description only), `FAILED` (no method produced content).
- Every attempt is recorded in `image_extractions.methods_attempted` (JSONB) with a reason.
- **Failed/offline images never contribute extracted text to the surrounding document** — only a visible note is added so the gap is auditable.
- **Traceability markers** wrap each image block in the enhanced Markdown:

```markdown
<!-- IMAGE_START image_number="3" image_id="..." start="3" end="3" status="OK" -->
... original image block ...
> *Extracted content (vlm_gemini):*
> $$ ... $$
<!-- IMAGE_END image_number="3" image_id="..." -->
```

---

## 7. Chunking Strategy and Configuration

- **Token-based**, using the **BGE-M3 tokenizer** for exact token counts and
  token-exact overlap.
- **Atomic units:** headings, prose paragraphs, tables, `$$ … $$` formula blocks,
  and image blocks. A table larger than the token budget is split by data rows
  with the header repeated in each part.
- **Logical boundaries:** splits at headings / blank-line paragraph boundaries.
- **Overlap:** carries the previous chunk's prose tail (140 tokens ≈ 17.5%).
- **Per-chunk metadata:** `chunk_id`, `doc_uid`, `circular_id`, `lifecycle_status`, `year`, `chunk_index`, `section_heading`, `chunk_type` (`prose|table|formula|mixed`), `token_count`, `image_numbers`, `content_sha256`.

| Env var | Default | Meaning |
| :--- | :--- | :--- |
| `CHUNK_MAX_TOKENS` | 800 | max tokens per chunk |
| `CHUNK_OVERLAP_TOKENS` | 140 | overlap tokens (~17.5%) |
| `CHUNK_MIN_TOKENS` | 40 | drop tiny trailing prose chunks |
| `TOKENIZER_NAME` | `BAAI/bge-m3` | tokenizer used for counting |

> A chunk can reach `800 + 140 = 940` tokens when overlap is prepended, still
> below the 1024-token embedding window.

---

## 8. Embedding Generation

> **Current implementation:** local **`BAAI/bge-m3`** (1024-d, MIT). No API key and
> no per-call cost. See `imp-15-12.md` for the full design.

- **Model:** `BAAI/bge-m3`, dimension **1024**, pinned revision
  `5617a9f61b028005a4858fdac845db406aefb181`.
- **Timing:** only after preprocessing + chunking.
- **Batching:** `EMBED_BATCH_SIZE` (default 16), with a lock so one model process
  serves all workers.
- **Validation:** every vector length is checked against `EMBED_DIM`; vectors are
  L2-normalised and checked for finite values.
- **Caching:** vectors cached by `model|revision|dim|content_sha256` in
  `data/processed/checkpoints/embedding_cache.sqlite` → unchanged chunks are never
  re-embedded.
- **Provenance:** `embedding_model`, `embedding_dim`, `embedding_revision` and
  `embedded_at` are stored with every vector.

| Env var | Default |
| :--- | :--- |
| `EMBED_PROVIDER` | `local` |
| `EMBEDDING_MODEL` | `BAAI/bge-m3` |
| `EMBED_DIM` | `1024` |
| `EMBED_BATCH_SIZE` | `16` |
| `EMBED_DEVICE` | `cpu` |
| `CHUNK_MAX_TOKENS` | `800` |
| `CHUNK_OVERLAP_TOKENS` | `140` (~17.5%) |
| `TOKENIZER_NAME` | `BAAI/bge-m3` |
| `IMAGE_METHODS` | `rapid_latex_ocr,vlm_gemini,context_only` |
| `IMAGE_MAX_VLM` | `60` (per-document VLM budget) |

---

## 9. PostgreSQL Schema and Relationships

Database: `rbi_circulars` (pgvector enabled).

```
circulars (doc_uid PK)
  ├─< circular_images     (image_id PK, doc_uid FK CASCADE)
  ├─< circular_tables     (table_id PK, doc_uid FK CASCADE)
  ├─< image_extractions   (extraction_id PK, doc_uid FK CASCADE)
  ├─< circular_chunks     (chunk_id PK, doc_uid FK CASCADE)
  └── pipeline_stages     (doc_uid PK/FK)
```

### `circular_chunks` (vector stage)
`chunk_id PK`, `doc_uid FK`, `circular_id`, `lifecycle_status`, `year`, `chunk_index` (UNIQUE with doc_uid), `section_heading`, `chunk_type`, `token_count`, `char_count`, `chunk_text`, `metadata JSONB`, `image_numbers JSONB`, `content_sha256`, **`embedding vector(1024)`**, `embedding_model`, `embedding_dim`, `embedding_revision`, `embedded_at`, `tsv tsvector GENERATED`, `created_at`.

Indexes: `doc_uid`, `circular_id`, `lifecycle_status`, **GIN(tsv)**, **HNSW(embedding vector_cosine_ops)**, unique `(doc_uid, chunk_index)`.

### `image_extractions`
Boundary numbers, `method_used`, `methods_attempted JSONB`, `status`, `failure_reason`, `extracted_text`, `anchor_marker`.

### `pipeline_stages`
`doc_uid`, `stage`, `chunk_count`, `embedding_count`, `images_ok`, `images_failed`, `error_message`, `updated_at`.

Large binaries (raw HTML/PDF/images) are **not** stored in Postgres — only references (`local_path`, `source_url`, `pdf_url`) and text/metadata are.

---

## 10. How to Configure and Run

### 10.1 Database (pgvector)
The Windows PostgreSQL service did not have `pgvector` and its `.env` password was a placeholder, so the pipeline uses a Docker `pgvector` container on port **5433**:

```powershell
docker run -d --name rbi-pgvector `
  -e POSTGRES_USER=postgres -e POSTGRES_PASSWORD=rbi_local_pass `
  -e POSTGRES_DB=rbi_circulars -p 5433:5432 `
  -v rbi_pgdata:/var/lib/postgresql pgvector/pgvector:pg18

docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "CREATE EXTENSION IF NOT EXISTS vector;"
```

> Note: for the pg18 image the volume must mount at `/var/lib/postgresql` (not `/var/lib/postgresql/data`).

`.env` must point at it:
```
PGHOST=localhost
PGPORT=5433
PGDBNAME=rbi_circulars
PGUSER=postgres
PGPASSWORD=rbi_local_pass
EMBED_PROVIDER=local
EMBEDDING_MODEL=BAAI/bge-m3
EMBED_DIM=1024
EMBED_DEVICE=cpu
```

### 10.2 Prerequisites
```powershell
cd D:\rbi-circulars-chatbot
.\venv\Scripts\python.exe -m pip install torch --index-url https://download.pytorch.org/whl/cpu
.\venv\Scripts\python.exe -m pip install -r requirements-preprocess.txt
```
`GEMINI_KEYS` / `API_KEYS` are **optional** and only used for the image-VLM
fallback. Embeddings run locally and need no key.

### 10.3 Generate the input documents (if not already done)
```powershell
.\venv\Scripts\python.exe run_preprocessing.py --scope active --limit 10 --load-pg
```

---

## 11. Process One Circular by ID

```powershell
# by RBI circular id
.\venv\Scripts\python.exe run_pipeline.py --circular-ids 13744

# rich circular with formulas/tables (optional VLM cap)
$env:IMAGE_MAX_VLM = "12"
.\venv\Scripts\python.exe run_pipeline.py --circular-ids 13730
```

---

## 12. Process the First 10 Circulars

```powershell
.\venv\Scripts\python.exe run_pipeline.py --limit 10
```

- `--limit N` → first N in catalog order.
- `--all` → every preprocessed packet available on disk.
- `--scope active|withdrawn|both`.
- `--circular-ids id1,id2,...` → explicit selection.

---

## 13. Resume Using Checkpoints

- Each stage is recorded in `pipeline_stages` (DB) and mirrored in `data/processed/checkpoints/pipeline_stages.json`.
- Re-running the same command **skips** documents already at/after a stage and only does missing work.
- Force a full re-run with `--force`.
- A single failed circular does not stop the run (per-document error isolation); the error is logged and its last good stage is preserved.

```powershell
.\venv\Scripts\python.exe run_pipeline.py --limit 10          # resumes
.\venv\Scripts\python.exe run_pipeline.py --limit 10 --force  # rebuild
```

---

## 14. Inspect Logs and Errors

- Structured log: `logs/pipeline.log` (timestamp + `[doc_uid]`).
- Per-document errors are logged with tracebacks and stored in `pipeline_stages.error_message`.
- Image failures: `SELECT * FROM image_extractions WHERE status <> 'OK';`

---

## 15. Verify Stored Data

```powershell
# consolidated verification report (no re-processing)
.\venv\Scripts\python.exe run_pipeline.py --verify-only --circular-ids 13752,13751,13750,13749,13748,13746,13747,13744,13745,13743,13730
```
Reports are written to `data/processed/checkpoints/reports/storage_verification_<timestamp>.md`.

Quick SQL checks:

```sql
SELECT count(*) FROM circulars;
SELECT doc_uid, stage, chunk_count, embedding_count, images_ok, images_failed FROM pipeline_stages ORDER BY doc_uid;
SELECT count(*) AS chunks, count(embedding) AS embedded FROM circular_chunks;
SELECT status, count(*) FROM image_extractions GROUP BY status;

-- similarity search (pgvector)
SELECT chunk_id, doc_uid,
       1 - (embedding <=> (SELECT embedding FROM circular_chunks WHERE chunk_id='active_13730_chunk_0010')) AS cosine_sim
FROM circular_chunks WHERE embedding IS NOT NULL
ORDER BY embedding <=> (SELECT embedding FROM circular_chunks WHERE chunk_id='active_13730_chunk_0010')
LIMIT 5;
```

---

## 16. Verified Test Results (this run)

| Metric | Result |
| :--- | :--- |
| Circulars processed + verified | **12** active |
| Chunks stored | **465** |
| Chunks embedded (1024-d) | **465 / 465** |
| Images tracked | **40** |
| Images faithfully extracted (VLM) | **14** |
| Images offline/context-only | **26** (VLM budget cap on `13730`) |
| Images failed | **0** |
| Verification checks | **15 / 15 PASS** |
| Similarity search | working (HNSW cosine) |

---

## 17. Known Limitations and Future Improvements

1. **Tokenizer:** the BGE-M3 tokenizer is used for exact counts, so chunk sizes
   and overlap match the embedding model. Keep the model/revision fixed once data
   is stored.
2. **VLM budget:** `IMAGE_MAX_VLM` caps vision calls per circular; uncapped images are marked `OFFLINE_ONLY` (not silently dropped). Raise the cap or run per-image batches.
3. **`rapid_latex_ocr` optional:** not installed by default, so compact formulas currently route to the VLM. Installing it would add a `$0` first-pass.
4. **Embedding throughput:** CPU inference dominates runtime (~10 s per chunk on
   this machine). The SQLite cache makes re-runs free; GPU would need a newer
   driver than the installed `451.67`.
5. **Production extraction quality:** the pre-processing stage still emits formula *placeholders* for HTML images (offline `AgentRouter`); the pipeline's image tracking recovers them via VLM, but porting the Hybrid Case-6 router into `src/preprocessing/` would improve the base extraction.
6. **Re-chunking resets embeddings:** the chunk stage replaces a document's chunks, so changed chunks are re-embedded (unchanged text is served from the SHA-256 cache).
7. **Retrieval not included:** this stage stops at storage, per scope.
```