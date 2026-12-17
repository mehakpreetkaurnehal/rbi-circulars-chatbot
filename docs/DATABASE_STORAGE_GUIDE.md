# Database Storage Guide — RBI Circulars (PostgreSQL + pgvector)

**Audience:** anyone who needs to verify, explain, or hand over how the extracted circular
data is stored. Written in plain language, in sequence, with exact field names and live numbers.

**Live snapshot date:** 15 Dec 2026 · Database `rbi_circulars` · Docker container `rbi-pgvector` · port **5433**

---

## 0. Quick answer first

| Question | Answer |
|---|---|
| Which database engine? | PostgreSQL **18** with the **pgvector** extension (v0.8.7) |
| Where does it run? | Inside the Docker container **`rbi-pgvector`** (host port **5433** → container port 5432) |
| How many **real tables**? | **8** base tables |
| Extra objects? | **2 views** + **2 extensions** (`plpgsql`, `vector`) |
| Total rows (all tables)? | **839** (12 circulars + 40 images + 17 tables + 40 image-extractions + 465 chunks + 12 pipeline_stages + 12 preprocessing_checkpoints + 241 stage-run rows) |
| Database size on disk? | ~**21 MB** |
| Encoding / collation | **UTF8** / `en_US.utf8` |
| Embedding column | `circular_chunks.embedding` → `vector(1024)` (all **465** filled, BGE-M3) |
| Companion files | `docs/database_tables_summary.csv`, `docs/database_columns.csv`, `docs/database_relationships.csv`, `docs/database_indexes.csv`, `docs/database_document_contents.csv`, `docs/database_pipeline_stages.csv` |

---

## 1. Where the data lives (two layers)

The pipeline keeps data in **two places on purpose**:

1. **Files on disk** (`D:\rbi-circulars-chatbot\data\processed\…`) — human-readable copies,
   portable JSON/Markdown, easy backup and traceability.
2. **PostgreSQL database** — the **queryable source of truth**, including the numeric vectors.

> Rule of thumb: **the database is the truth**; the files are copies you can read by eye.

```
Files:      data/processed/{json, markdown, markdown_enhanced, chunks, images, checkpoints}
Database:   rbi_circulars  (inside Docker container rbi-pgvector, port 5433)
```

---

## 2. How Docker fits in (short and simple)

- **Docker** packs an application and everything it needs into a **container** (a self-contained box).
- We use the image **`pgvector/pgvector:pg18`** because it already contains
  **PostgreSQL 18 + pgvector** — no manual installation, no conflicts.
- The container is named **`rbi-pgvector`**. Its port **5432** is published on the host as **5433**,
  so it never clashes with any normal PostgreSQL on 5432.
- Data is stored in a **named volume** `rbi_pgdata` (mounted at `/var/lib/postgresql` inside the
  container). A volume survives **stop / start / container deletion**, so the data is not lost.

**The connection chain:**

```
Python code (reads .env: PGHOST=localhost, PGPORT=5433, PGDATABASE=rbi_circulars,
             PGUSER=postgres, PGPASSWORD=rbi_local_pass)
        │
        ▼
psycopg2 driver ──► localhost:5433  ──► Docker forwards to container :5432
                                              │
                                              ▼
                                   PostgreSQL 18 + pgvector
                                              │
                                              ▼
                                   volume rbi_pgdata (persistent)
```

**Container commands:**

```powershell
docker ps --filter name=rbi-pgvector                 # is it running?
docker start rbi-pgvector                             # start after a reboot
docker stop  rbi-pgvector                             # stop safely
docker exec -it rbi-pgvector psql -U postgres -d rbi_circulars   # open SQL shell
\q                                                     # quit the SQL shell
```

---

## 3. How many tables, and what each one is for

There are **8 real (BASE) tables**. Seven of them belong to one circular and are linked to the
`circulars` table; they all cascade-delete when the circular is deleted.

| # | Table | Rows (live) | Size | Primary key | Foreign key | Purpose |
|---|---|---|---|---|---|---|
| 1 | `circulars` | 12 | 1288 kB | `doc_uid` | — | One row per circular: all metadata + the full clean text |
| 2 | `circular_images` | 40 | 120 kB | `image_id` | `doc_uid → circulars` | Original image records (path, size, context, anchor) |
| 3 | `circular_tables` | 17 | 144 kB | `table_id` | `doc_uid → circulars` | Extracted tables (Markdown / HTML / JSON) |
| 4 | `image_extractions` | 40 | 112 kB | `extraction_id` | `doc_uid → circulars` | Per-image tracking: start/end numbers, method, status, extracted text |
| 5 | `circular_chunks` | 465 | 11 MB | `chunk_id` | `doc_uid → circulars` | The searchable pieces: chunk text + `embedding vector(1024)` + keyword index |
| 6 | `pipeline_stages` | 12 | 80 kB | `doc_uid` | `doc_uid → circulars` | Latest stage + counts per circular |
| 7 | `pipeline_stage_runs` | 241 | 168 kB | `run_id` | `doc_uid → circulars` | **Every** stage attempt: status, timing, inputs/outputs, errors |
| 8 | `preprocessing_checkpoints` | 12 | 32 kB | `doc_uid` | `doc_uid → circulars` | Stage-2 (preprocessing) status + content hash + duration |

**Plus 2 views** (they store nothing; they are saved SELECT queries over `circulars`):

| View | What it shows | Rows |
|---|---|---|
| `active_notifications_preprocessed` | `SELECT … FROM circulars WHERE lifecycle_status = 'ACTIVE'` | 12 |
| `withdrawn_circulars_preprocessed` | `SELECT … FROM circulars WHERE lifecycle_status = 'WITHDRAWN'` | 0 |

**Plus 2 extensions:**

| Extension | Version | Why needed |
|---|---|---|
| `plpgsql` | 1.0 | Standard procedural language (comes with Postgres) |
| `vector` | 0.8.7 | Adds the `vector` data type and similarity operators/search |

---

## 4. The relationship map (how everything is connected)

```
                         ┌──────────────────────────────┐
                         │          circulars           │   (1 row per circular)
                         │  PK: doc_uid                 │
                         └──────────────┬───────────────┘
                                        │ doc_uid (FK, ON DELETE CASCADE)
        ┌───────────────┬───────────────┼───────────────┬────────────────┐
        ▼               ▼               ▼               ▼                ▼
 circular_images  circular_tables  image_extractions  circular_chunks  pipeline_stages
 (many)           (many)           (many)             (many)           (one)
 PK image_id      PK table_id      PK extraction_id   PK chunk_id      PK doc_uid
                                                               \
                                                                preprocessing_checkpoints
                                                                (one)  PK doc_uid

Key idea:  1 circular  →  many images / tables / image-extractions / chunks
           1 circular  →  exactly 1 pipeline_stages row and 1 preprocessing_checkpoints row
```

**Key terms used above**

- **Primary Key (PK):** the unique identity of a row (e.g., `doc_uid`).
- **Foreign Key (FK):** a column that points to another table's PK (e.g., a chunk's `doc_uid`
  points to `circulars.doc_uid`).
- **ON DELETE CASCADE:** deleting the parent circular automatically deletes its child rows.
- **UNIQUE constraint:** e.g., a circular can't have two chunks with the same `chunk_index`.

---

## 5. Field-by-field reference (every column explained)

Legend: **NN** = NOT NULL (required) · nullable = may be empty (`NULL`).

### 5.1 `circulars` — one row per circular (29 columns)

| Column | Type | Null | Default / Key | Meaning |
|---|---|---|---|---|
| `doc_uid` | text | NN | **PK** | Internal document id, e.g. `active_13730` |
| `circular_id` | text | yes | | RBI circular number id, e.g. `13730` |
| `lifecycle_status` | text | NN | | `ACTIVE` or `WITHDRAWN` |
| `sub_category` | text | yes | | RBI sub-category label |
| `year` | integer | NN | | Issue year |
| `issue_date` | text | yes | | Date as shown on the page (kept verbatim) |
| `circular_number` | text | yes | | Full circular number string |
| `rbi_circular_no` | text | yes | | RBI's own circular number reference |
| `title` | text | NN | | Circular title |
| `department` | text | yes | | Issuing department |
| `addressed_to` | text | yes | | "Addressed to" line |
| `source_url` | text | yes | | Original HTML URL |
| `pdf_url` | text | yes | | Original PDF URL |
| `format_classification` | text | NN | | Detected format (e.g. HTML_PRIMARY) |
| `source_strategy` | text | NN | | Which extraction route was chosen |
| `has_withdrawn_watermark` | boolean | NN | `false` | Whether a WITHDRAWN watermark was found |
| `withdrawn_watermark_url` | text | yes | | Watermark image URL, if any |
| `pdf_page_count` | integer | yes | | Pages in the PDF |
| `has_images` | boolean | NN | `false` | Any images? |
| `image_count` | integer | NN | `0` | Number of images |
| `has_tables` | boolean | NN | `false` | Any tables? |
| `has_complex_tables` | boolean | NN | `false` | Any merged/complex tables? |
| `table_count` | integer | NN | `0` | Number of tables |
| `clean_markdown` | text | NN | | The **full cleaned document text** (Markdown) |
| `plain_text` | text | yes | | Plain-text version |
| `markdown_path` | text | yes | | Path to the Markdown file on disk |
| `json_path` | text | yes | | Path to the JSON packet on disk |
| `content_sha256` | text | NN | | SHA-256 of the content (change detection) |
| `processed_at` | timestamptz | NN | `now()` | When this row was written |

### 5.2 `circular_images` — original image records (17 columns)

| Column | Type | Null | Key | Meaning |
|---|---|---|---|---|
| `image_id` | text | NN | **PK** | e.g. `active_13730_img_01` |
| `doc_uid` | text | NN | FK | Owner circular |
| `circular_id` | text | yes | | RBI circular id |
| `sequence_no` | integer | NN | | Order within the circular (1,2,3…) |
| `source_type` | text | NN | | `HTML` or `PDF` |
| `original_src` | text | yes | | Original image URL in the page |
| `local_path` | text | NN | | Where the image file is saved on disk |
| `width_px` / `height_px` | integer | yes | | Image dimensions |
| `file_bytes` | integer | yes | | File size |
| `page_number` | integer | yes | | Page (for PDF images) |
| `anchor_marker` | text | NN | | The placeholder in the text, e.g. `[[IMAGE_REF: active_13730_img_01]]` |
| `preceding_context` | text | yes | | Text right **before** the image (for position check) |
| `following_context` | text | yes | | Text right **after** the image |
| `image_category` | text | yes | | e.g. figure, logo, formula |
| `agent_status` / `agent_description` | text | yes | | Any agent/vision note |

### 5.3 `circular_tables` — extracted tables (14 columns)

| Column | Type | Null | Key | Meaning |
|---|---|---|---|---|
| `table_id` | text | NN | **PK** | e.g. `active_13730_tbl_01` |
| `doc_uid` | text | NN | FK | Owner circular |
| `circular_id` | text | yes | | RBI circular id |
| `sequence_no` | integer | NN | | Table order in the document |
| `row_count` / `col_count` | integer | NN | | Table dimensions |
| `is_complex_merged` | boolean | NN | `false` | Had rowspan/colspan merges? |
| `extraction_method` | text | NN | | e.g. `DETERMINISTIC_2D_UNFOLD`, `DETERMINISTIC_FLAT` |
| `anchor_marker` | text | NN | | Placeholder, e.g. `[[TABLE_REF: …]]` |
| `table_markdown` | text | NN | | Table as Markdown (searchable) |
| `table_html` | text | yes | | Original HTML table |
| `table_json` | jsonb | yes | | 2-D array form of the table |
| `agent_status` / `agent_summary` | text | yes | | Any agent note |

### 5.4 `image_extractions` — per-image tracking (17 columns) ← *added by the new pipeline*

| Column | Type | Null | Key | Meaning |
|---|---|---|---|---|
| `extraction_id` | text | NN | **PK** | e.g. `active_13744_imgext_01` |
| `doc_uid` | text | NN | FK | Owner circular |
| `circular_id` | text | yes | | RBI circular id |
| `image_id` | text | yes | | Links to `circular_images.image_id` |
| `image_number` | integer | NN | | Image sequence number in the document |
| `image_start_image_number` | integer | NN | | **Start** of the image's position range = its number |
| `image_end_image_number` | integer | NN | | **End** of the image's position range = its number |
| `source_type` | text | yes | | `HTML` / `PDF` |
| `local_path` | text | yes | | Image file path |
| `image_category` | text | yes | | figure / formula / … |
| `method_used` | text | yes | | Which method finally worked (`vlm_gemini`, `context_only`, …) |
| `methods_attempted` | jsonb | yes | | Full attempt history (method + result) |
| `status` | text | NN | | `OK` / `OFFLINE_ONLY` / `FAILED` |
| `failure_reason` | text | yes | | Filled only when it failed |
| `extracted_text` | text | yes | | The text/LaTeX read from the image (only when `OK`) |
| `anchor_marker` | text | yes | | The in-text placeholder |
| `created_at` | timestamptz | NN | `now()` | When written |

> **Live status split:** 40 images → `OK` = 14, `OFFLINE_ONLY` = 26, `FAILED` = 0.

### 5.5 `circular_chunks` — the searchable pieces + vectors (17 columns) ← *core of retrieval*

| Column | Type | Null | Key | Meaning |
|---|---|---|---|---|
| `chunk_id` | text | NN | **PK** | e.g. `active_13730_chunk_0010` |
| `doc_uid` | text | NN | FK | Owner circular |
| `circular_id` | text | yes | | RBI circular id |
| `lifecycle_status` | text | NN | | Copied from the circular (`ACTIVE`/`WITHDRAWN`) for fast filtering |
| `year` | integer | yes | | Copied for filtering |
| `chunk_index` | integer | NN | UNIQUE with `doc_uid` | Position of the chunk (1,2,3…) |
| `section_heading` | text | yes | | Nearest heading above the chunk |
| `chunk_type` | text | NN | | `prose` / `table` / `formula` / `mixed` |
| `token_count` | integer | yes | | Size in tokens (~800 target) |
| `char_count` | integer | yes | | Size in characters |
| `chunk_text` | text | NN | | The actual text of the chunk |
| `metadata` | jsonb | yes | | Extra info (chunk_type, section_heading, token_count) |
| `image_numbers` | jsonb | yes | | Array of image numbers referenced in the chunk |
| `content_sha256` | text | NN | | Hash of the chunk text |
| `embedding` | vector(1024) | yes | HNSW index | The 1024-number BGE-M3 meaning vector |
| `embedding_model` | text | yes | | Model that produced the vector (`BAAI/bge-m3`) |
| `embedding_dim` | integer | yes | | Declared dimension (1024) |
| `embedding_revision` | text | yes | | Pinned model commit for reproducibility |
| `embedded_at` | timestamptz | yes | | When the vector was written |
| `tsv` | tsvector | yes | GIN index | **Generated** keyword index from `chunk_text` (for full-text search) |
| `created_at` | timestamptz | NN | `now()` | When written |

> **Live split by type:** `prose` 420, `mixed` 43, `table` 2 (total **465**, all embedded).
> Note: `tsv` is a **generated column** — you never write it; Postgres builds it from `chunk_text`.

### 5.6 `pipeline_stages` — resume + status (8 columns)

| Column | Type | Null | Key | Meaning |
|---|---|---|---|---|
| `doc_uid` | text | NN | **PK + FK** | Circular id |
| `stage` | text | NN | `PENDING` | `PENDING → LOADED → PREPROCESSED → CHUNKED → EMBEDDED → STORED → VERIFIED` |
| `chunk_count` | integer | NN | `0` | How many chunks were stored |
| `embedding_count` | integer | NN | `0` | How many chunks got a vector |
| `images_ok` | integer | NN | `0` | Images successfully read |
| `images_failed` | integer | NN | `0` | Images that failed |
| `error_message` | text | yes | | Reason if a stage failed |
| `updated_at` | timestamptz | NN | `now()` | Last change |

> All **12** rows are currently `VERIFIED` - this is what makes re-runs cheap (already done work is skipped).

### 5.7 `preprocessing_checkpoints` — Stage-2 status (6 columns)

| Column | Type | Null | Key | Meaning |
|---|---|---|---|---|
| `doc_uid` | text | NN | **PK + FK** | Circular id |
| `status` | text | NN | | e.g. `DB_SAVED` |
| `content_sha256` | text | yes | | Hash of the preprocessed content |
| `duration_seconds` | real | yes | | How long preprocessing took |
| `error_message` | text | yes | | Error if any |
| `updated_at` | timestamptz | NN | `now()` | Last change |

### 5.8 `pipeline_stage_runs` — every stage attempt (13 columns)

| Column | Type | Null | Key | Meaning |
|---|---|---|---|---|
| `run_id` | bigint | NN | **PK** | Auto-increment attempt id |
| `doc_uid` | text | NN | **FK → circulars** | Owner circular |
| `stage` | text | NN | | `LOADED` / `PREPROCESSED` / `CHUNKED` / `EMBEDDED` / `STORED` |
| `status` | text | NN | | `RUNNING` / `SUCCESS` / `FAILED` / `SKIPPED` / `ABANDONED` |
| `started_at` | timestamptz | NN | `now()` | When the attempt began |
| `finished_at` | timestamptz | yes | | When it ended |
| `duration_ms` | integer | yes | | Measured duration |
| `input_ref` | text | yes | | File/table the stage read |
| `output_ref` | text | yes | | File/table the stage wrote |
| `records_in` | integer | yes | | How many records went in |
| `records_out` | integer | yes | | How many came out |
| `error_message` | text | yes | | Failure reason |
| `details` | jsonb | yes | | Tokenizer, model, image counts, etc. |

This is the audit trail. `pipeline_stages` answers *"where is this circular now?"*;
`pipeline_stage_runs` answers *"what happened, when, how long did it take, and why
did it fail?"*.

> **Live counts:** `SUCCESS` 129, `SKIPPED` 108, `ABANDONED` 4 (from interrupted
> early attempts), total 241. `SKIPPED` rows are normal resume/adoption records:
> they prove a stage was already complete. `ABANDONED` rows are historical and
> never used to decide resume.

---

## 6. Indexes (why queries are fast)

| Table | Index | Type | Speeds up |
|---|---|---|---|
| `circular_chunks` | `circular_chunks_pkey` | btree UNIQUE | Lookup by `chunk_id` |
| `circular_chunks` | `circular_chunks_doc_uid_chunk_index_key` | btree UNIQUE | Enforces one row per (circular, position) |
| `circular_chunks` | `idx_chunks_doc_uid` | btree | All chunks of one circular |
| `circular_chunks` | `idx_chunks_circular_id` | btree | Filter by circular id |
| `circular_chunks` | `idx_chunks_status` | btree | Filter by `ACTIVE`/`WITHDRAWN` |
| `circular_chunks` | `idx_chunks_embedding_model` | btree | Filter/audit by embedding model |
| `circular_chunks` | `idx_chunks_embedding_hnsw` | **HNSW (vector_cosine_ops)** | Fast "find most similar meaning" search |
| `circular_chunks` | `idx_chunks_tsv` | **GIN (tsvector)** | Fast keyword / full-text search |
| `circular_images` | `circular_images_pkey`, `idx_circular_images_doc` | btree | Lookup + by circular |
| `circular_tables` | `circular_tables_pkey`, `idx_circular_tables_doc` | btree | Lookup + by circular |
| `circulars` | `circulars_pkey`, `idx_circulars_circular_id`, `idx_circulars_lifecycle`, `idx_circulars_year` | btree | Lookup + filter by id/status/year |
| `image_extractions` | `image_extractions_pkey`, `idx_image_extractions_doc`, `idx_image_extractions_status` | btree | Lookup + by circular / status |
| `pipeline_stages` | `pipeline_stages_pkey`, `idx_pipeline_stages_stage` | btree | Lookup + by stage |
| `pipeline_stage_runs` | `pipeline_stage_runs_pkey`, `idx_stage_runs_doc_stage`, `idx_stage_runs_status` | btree | Lookup + latest attempts per doc/stage + failures |
| `preprocessing_checkpoints` | `preprocessing_checkpoints_pkey` | btree | Lookup |

The full exported list is in **`docs/database_indexes.csv`** (21 indexes in the
10 Dec snapshot; **25 live** after the BGE-M3 migration added the vector
provenance and stage-run indexes).

---

## 7. Live contents per circular (proof it is all linked)

| doc_uid | circular_id | status | chunks | embedded | images | images OK | images offline | tables | md chars | stage |
|---|---|---|---|---|---|---|---|---|---|---|
| active_12815 | 12815 | ACTIVE | 257 | 257 | 0 | 0 | 0 | 0 | 818,089 | VERIFIED |
| active_13730 | 13730 | ACTIVE | 107 | 107 | 38 | 12 | 26 | 2 | 250,874 | VERIFIED |
| active_13743 | 13743 | ACTIVE | 46 | 46 | 1 | 1 | 0 | 5 | 141,082 | VERIFIED |
| active_13744 | 13744 | ACTIVE | 7 | 7 | 1 | 1 | 0 | 1 | 4,371 | VERIFIED |
| active_13745 | 13745 | ACTIVE | 6 | 6 | 0 | 0 | 0 | 1 | 13,154 | VERIFIED |
| active_13746 | 13746 | ACTIVE | 3 | 3 | 0 | 0 | 0 | 3 | 5,406 | VERIFIED |
| active_13747 | 13747 | ACTIVE | 4 | 4 | 0 | 0 | 0 | 0 | 7,396 | VERIFIED |
| active_13748 | 13748 | ACTIVE | 4 | 4 | 0 | 0 | 0 | 0 | 7,189 | VERIFIED |
| active_13749 | 13749 | ACTIVE | 7 | 7 | 0 | 0 | 0 | 0 | 10,545 | VERIFIED |
| active_13750 | 13750 | ACTIVE | 2 | 2 | 0 | 0 | 0 | 0 | 3,626 | VERIFIED |
| active_13751 | 13751 | ACTIVE | 19 | 19 | 0 | 0 | 0 | 3 | 52,525 | VERIFIED |
| active_13752 | 13752 | ACTIVE | 3 | 3 | 0 | 0 | 0 | 2 | 5,906 | VERIFIED |

**Integrity results (live):** orphan chunks = **0**, orphan images = **0**, orphan extractions = **0**.
Every embedding is **1024-dimensional** (465 of 465) and comes from `BAAI/bge-m3`.

*(This exact table is exported as `docs/database_document_contents.csv`.)*

---

## 8. What each CSV file contains

All in `D:\rbi-circulars-chatbot\docs\`. These CSV files were exported on
**10 Dec 2026** (the 768-d snapshot). The live schema after the BGE-M3 migration
now has **8 base tables, 183 columns, 16 constraints (8 PK, 7 FK, 1 UNIQUE) and
25 indexes**; the per-document counts below are the live 1024-d values. Regenerate
the CSVs if you need a byte-for-byte current export.

| File | Snapshot rows | Columns (header) | Use it to… |
|---|---|---|---|
| `database_tables_summary.csv` | 9 → live 10 | table_name, relation_type, row_count, column_count, total_size, primary_key, foreign_keys | See **how many tables**, their sizes, keys |
| `database_columns.csv` | 166 → live 183 | table_name, relation_type, position, column_name, data_type, max_length, is_nullable, is_generated, column_default, is_primary_key, is_foreign_key, references_column | See **every field** of every table, in order |
| `database_relationships.csv` | 17 → live 16 constraints (PK/FK/UNIQUE) | table_name, constraint_type, constraint_name, column_name, ref_table, ref_column, on_delete | See all PK/FK/UNIQUE links and cascade rules |
| `database_indexes.csv` | 21 → live 25 | tablename, indexname, indexdef | See every index (including HNSW + GIN) |
| `database_document_contents.csv` | 11 | doc_uid, circular_id, lifecycle_status, year, issue_date, title, chunks, chunks_embedded, images, images_ok, images_offline, images_failed, tables_count, markdown_chars, stage | See **what is stored per circular** |
| `database_pipeline_stages.csv` | 11 | doc_uid, stage, chunk_count, embedding_count, images_ok, images_failed, error_message, updated_at | See the **processing status** per circular |

Open them in Excel/Sheets (they are UTF-8 CSV with a header row).

---

## 9. How to inspect the data yourself (copy-paste)

### 9.1 Files on disk
```powershell
cd D:\rbi-circulars-chatbot
Get-Content data\processed\chunks\active\active_13730.jsonl -TotalCount 1        # one chunk
Get-Content data\processed\markdown_enhanced\active\active_13730.md -TotalCount 40
Select-String -Path data\processed\markdown_enhanced\active\active_13730.md -Pattern "IMAGE_START" | Select-Object -First 2
```

### 9.2 Database — list tables and counts
```powershell
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "\dt"
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "\dv"
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT (SELECT count(*) FROM circulars) AS circulars, (SELECT count(*) FROM circular_chunks) AS chunks, (SELECT count(*) FROM circular_chunks WHERE embedding IS NOT NULL) AS embedded;"
```

### 9.3 Database — inspect one circular end to end
```powershell
# The circular row
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT doc_uid, circular_id, lifecycle_status, title FROM circulars WHERE doc_uid='active_13730';"

# Its chunks (text + which images they reference + vector length)
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT chunk_id, chunk_type, token_count, image_numbers, vector_dims(embedding) AS dim, left(chunk_text,90) AS text FROM circular_chunks WHERE doc_uid='active_13730' ORDER BY chunk_index LIMIT 3;"

# Its image tracking
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT image_number, image_start_image_number, image_end_image_number, method_used, status FROM image_extractions WHERE doc_uid='active_13730' ORDER BY image_number LIMIT 8;"

# Its tables
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT table_id, sequence_no, row_count, col_count, extraction_method FROM circular_tables WHERE doc_uid='active_13730' ORDER BY sequence_no;"
```

### 9.4 Database — prove similarity search works
```powershell
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT chunk_id, 1-(embedding <=> (SELECT embedding FROM circular_chunks WHERE chunk_id='active_13730_chunk_0010')) AS similarity FROM circular_chunks WHERE embedding IS NOT NULL ORDER BY embedding <=> (SELECT embedding FROM circular_chunks WHERE chunk_id='active_13730_chunk_0010') LIMIT 5;"
```
(The chunk compared with itself returns similarity ~**1.0**.)

### 9.5 Database — full-text (keyword) search proof
```powershell
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT chunk_id, ts_rank(tsv, to_tsquery('english','cyber & resilience')) AS rank FROM circular_chunks WHERE tsv @@ to_tsquery('english','cyber & resilience') ORDER BY rank DESC LIMIT 5;"
```

### 9.6 Database — integrity checks
```powershell
# No orphan chunks
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT count(*) FROM circular_chunks c LEFT JOIN circulars d ON c.doc_uid=d.doc_uid WHERE d.doc_uid IS NULL;"
# Contiguous chunk indices (min/max/count should line up)
docker exec rbi-pgvector psql -U postgres -d rbi_circulars -c "SELECT doc_uid, min(chunk_index), max(chunk_index), count(*) FROM circular_chunks GROUP BY doc_uid ORDER BY doc_uid;"
```

---

## 10. How a circular is written (order of operations)

1. **Load** the JSON packet → insert/update the `circulars` row.
2. **Insert children** → `circular_images` and `circular_tables` (old rows for that doc are replaced).
3. **Image tracking** → replace `image_extractions` rows; write `IMAGE_START/END` markers in the enhanced Markdown.
4. **Chunk** → replace `circular_chunks` rows (embedding is empty at this point).
5. **Embed** → `UPDATE circular_chunks SET embedding = '[…]'::vector` (1024 numbers each).
6. **Stage** → upsert `pipeline_stages`.
7. **Commit** → all changes become permanent together.

> Design choice: the **document is stored before chunking**, so you can re-chunk and re-embed
> later without re-extracting. The **file copies** are written in the same pass for traceability.

---

## 11. Sample stored rows (what the data actually looks like)

**`circular_chunks` (text + vector + image refs):**
```
chunk_id                 = active_13730_chunk_0001
chunk_type               = prose
token_count              = 728
section_heading          = Reserve Bank of India (Commercial Banks – Forthcoming Instructions)…
image_numbers            = []            (jsonb array)
content_sha256           = <64-char hash>
embedding                = [0.0123, -0.0456, …]  (1024 floats)
tsv                      = '/2026-rb':44,114,196 … (auto-generated)
```

**`image_extractions`:**
```
extraction_id            = active_13744_imgext_01
image_number             = 1
image_start_image_number = 1
image_end_image_number   = 1
method_used              = vlm_gemini
status                   = OK
extracted_text           = { "content_type": "standalone_formula", "markdown": "…" }
```

**`circular_images`:**
```
image_id      = active_13730_img_01
sequence_no   = 1
source_type   = HTML
local_path    = data/processed/images/active/13730/active_13730_img_01.jpg
width_px      = 673     height_px = 242     file_bytes = 41081
anchor_marker = [[IMAGE_REF: active_13730_img_01]]
```

**`circular_tables`:**
```
table_id          = active_13730_tbl_01
sequence_no       = 1
row_count         = 12     col_count = 4     is_complex_merged = true
extraction_method = DETERMINISTIC_2D_UNFOLD
table_markdown    = **Table 1** … | Instrument | Mi | Si | Ei | …
```

---

## 12. Notes, gotchas, and things to watch

- **`embedding` dimension is fixed at creation.** `vector(1024)` is baked into the schema;
  changing the embedding model's dimension later means recreating that column and **re-embedding all chunks**.
- **`tsv` is generated** — never insert into it manually.
- **Views are read-only shortcuts** over `circulars`; they store no rows of their own.
- **Cascade delete** means removing a `circulars` row removes all its images, tables,
  extractions, chunks, and stage rows. Use with care.
- **All children are keyed by `doc_uid`** (not `circular_id`), so `doc_uid` is the join key everywhere.
- **Nullable fields are intentional** — the pipeline never invents missing metadata; unknown values stay `NULL`.
- **`pipeline_stages.stage = VERIFIED`** is what lets a re-run skip already-finished work.

---

## 13. One-line map of the whole system

```
RBI page → HTML/PDF (files) → extract → JSON packet (file)
   → circulars row (DB) → clean text → image tracking (image_extractions + markers)
   → chunk (circular_chunks, embedding empty + .jsonl file)
   → embed (fill embedding vector(1024))
   → status (pipeline_stages)
   → verify (report)
All inside Docker container "rbi-pgvector"; data persisted in volume "rbi_pgdata";
your code connects through localhost:5433.
```
