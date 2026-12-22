# Complete Pipeline — RBI Circulars Chatbot (22 December 2026)

This document explains the **entire implemented pipeline end to end**, in simple language, with special focus on:

- how documents are saved, chunked, embedded and indexed in PostgreSQL + pgvector,
- how a user question becomes evidence for answer generation,
- how keyword search, semantic search and structured lookup work,
- how their scores are combined, normalized, reranked and filtered,
- how the number of chunks is decided,
- what happens when that number is increased or decreased,
- why the current settings were chosen and what the ideal range is.

It follows the actual code in:

- `run_preprocessing.py` and `src/preprocessing/`
- `run_pipeline.py` and `src/pipeline/`
- `run_retrieval.py` and `src/retrieval/`
- `run_answer_generation.py`
- `run_ui.py` and `ui/`

---

## Table of Contents

1. [The whole journey in one picture](#1-the-whole-journey-in-one-picture)
2. [Step 1 — Documents enter the system (raw ingestion)](#2-step-1--documents-enter-the-system-raw-ingestion)
3. [Step 2 — Raw documents become clean Markdown and JSON](#3-step-2--raw-documents-become-clean-markdown-and-json)
4. [Step 3 — Text becomes chunks](#4-step-3--text-becomes-chunks)
5. [Step 4 — Chunks become vectors (embeddings)](#5-step-4--chunks-become-vectors-embeddings)
6. [Step 5 — How data is saved in PostgreSQL + pgvector](#6-step-5--how-data-is-saved-in-postgresql--pgvector)
7. [Step 6 — What "indexing" means in this project](#7-step-6--what-indexing-means-in-this-project)
8. [Step 7 — A question arrives: the retrieval pipeline step by step](#8-step-7--a-question-arrives-the-retrieval-pipeline-step-by-step)
9. [Step 8 — Search method A: structured lookup](#9-step-8--search-method-a-structured-lookup)
10. [Step 9 — Search method B: semantic vector search](#10-step-9--search-method-b-semantic-vector-search)
11. [Step 10 — Search method C: keyword / full-text search](#11-step-10--search-method-c-keyword--full-text-search)
12. [Step 11 — Combining the three searches with RRF](#12-step-11--combining-the-three-searches-with-rrf)
13. [Step 12 — Reranking with a local cross-encoder](#13-step-12--reranking-with-a-local-cross-encoder)
14. [Step 13 — Final selection and safety gates](#14-step-13--final-selection-and-safety-gates)
15. [Step 14 — Evidence assembly and confidence](#15-step-14--evidence-assembly-and-confidence)
16. [Step 15 — Answer generation with the LLM](#16-step-15--answer-generation-with-the-llm)
17. [Step 16 — Citation validation and saving answers](#17-step-16--citation-validation-and-saving-answers)
18. [Step 17 — Chat UI and database persistence](#18-step-17--chat-ui-and-database-persistence)
19. [How scores are normalized, ranked and compared (summary)](#19-how-scores-are-normalized-ranked-and-compared-summary)
20. [How the number of chunks is decided](#20-how-the-number-of-chunks-is-decided)
21. [What happens if you increase or decrease the number of chunks](#21-what-happens-if-you-increase-or-decrease-the-number-of-chunks)
22. [What is the ideal chunk number for this project and why](#22-what-is-the-ideal-chunk-number-for-this-project-and-why)
23. [How keyword, semantic, mixed and structured queries flow through the system](#23-how-keyword-semantic-mixed-and-structured-queries-flow-through-the-system)
24. [Configuration settings that control retrieval and answers](#24-configuration-settings-that-control-retrieval-and-answers)
25. [How retrieval quality is measured and tuned](#25-how-retrieval-quality-is-measured-and-tuned)
26. [Key limitations and practical advice](#26-key-limitations-and-practical-advice)

---

## 1. The whole journey in one picture

```
RBI website (HTML + PDF)
        │
        ▼
[1] Raw ingestion            ingest_notifications.py
                             extract_withdrawn_circulars.py
                             scrape_circular_details.py
                             download_all_contents.py
        │
        ▼
[2] Preprocessing            run_preprocessing.py + src/preprocessing/
    clean text, images, tables, Markdown, JSON
        │
        ▼
[3] Chunking                 src/pipeline/chunking.py
    document → chunk_1 ... chunk_N (about 800 tokens each)
        │
        ▼
[4] Embedding                src/pipeline/embeddings.py
    chunk → 1024-number vector (BAAI/bge-m3, local)
        │
        ▼
[5] Storage + Indexing       PostgreSQL + pgvector
    circular_chunks rows + GIN text index + HNSW vector index
        │
        ▼
[6] User question
        │
        ├── structured lookup (quoted circular ID / RBI reference)
        ├── semantic vector search (pgvector cosine, top 50)
        └── keyword full-text search (PostgreSQL tsv + GIN, top 50)
        │
        ▼
[7] RRF fusion               combine ranked lists, structured boost
        │
        ▼
[8] Local reranker           BGE cross-encoder scores up to 12 candidates (0..1)
        │
        ▼
[9] Selection + gates        min score, max 2 per circular, no adjacent chunks
        │  final top 6 evidence chunks
        ▼
[10] Evidence context        numbered [1]...[6] block with metadata
        │  optional table markdown enrichment for table markers
        ▼
[11] LLM answer generation   Gemini API (JSON) or local Ollama qwen2.5:7b (JSON)
        │
        ▼
[12] Citation validation     compare citations with actual evidence
        │
        ▼
[13] UI + database           shown in chat UI, saved in chat_conversations / chat_messages
```

Everything before step 6 happens **once** when the knowledge base is built.  
Steps 6–13 happen **every time a user asks a question**.

---

## 2. Step 1 — Documents enter the system (raw ingestion)

### What happens

RBI publishes two kinds of circular collections:

1. **Active notifications** (current circulars) — handled by `ingest_notifications.py`.
2. **Withdrawn circulars** (historical archive) — handled by three scripts:
   - `extract_withdrawn_circulars.py` (catalogue of withdrawn circulars)
   - `scrape_circular_details.py` (details of each circular page)
   - `download_all_contents.py` (raw HTML and PDF files)

### What is stored

| Raw item | Location |
| :--- | :--- |
| Active notification HTML | `data/notifications/html/notification_<id>.html` |
| Active notification PDF | `data/notifications/pdfs/notification_<id>.pdf` |
| Active catalogue | `data/active_notifications.json` and `.csv` |
| Withdrawn raw HTML | `data/html/circular_<id>.html` |
| Withdrawn raw PDFs | `data/pdfs/` |
| Withdrawn catalogue | `data/all_withdrawn_circulars.json` and `.csv` |
| Raw SQLite | `data/rbi_withdrawn_circulars.db` |

### Why

- Keeps the original source safe.
- Avoids re-downloading from RBI every time processing logic changes.
- Provides metadata (title, date, department, circular number, URLs, text lengths) used to decide how to process each document.

### Important fields used later

- `doc_uid`: unique ID, e.g. `active_12776`, `withdrawn_13065`.
- `circular_id`: RBI's page ID, e.g. `12776`.
- `has_html`: whether a local HTML file exists.
- `html_text_chars`, `pdf_text_chars`: sizes used to choose the extraction strategy.
- `lifecycle_status`: `ACTIVE` or `WITHDRAWN`.

Only **ACTIVE** documents are used by the chatbot for answering. Withdrawn documents are stored and indexed too, but retrieval filters them out.

---

## 3. Step 2 — Raw documents become clean Markdown and JSON

Entry point: `run_preprocessing.py`  
Code: `src/preprocessing/`

### 3.1 Source routing (`source_router.py`)

Each document gets a `CircularTask` and one of three strategies:

| Strategy | When chosen | What happens |
| :--- | :--- | :--- |
| `METADATA_CARD` | No usable local HTML | Create a short factual Markdown card from metadata. |
| `HTML_COVER_PLUS_PDF` | HTML exists, but PDF text is much larger: `pdf_chars > max(html_chars × 1.3, html_chars + 1500)` | Process HTML body and append full PDF text as an enclosed regulatory document. |
| `HTML_PRIMARY` | HTML exists and is the main source | Process HTML only. |

### 3.2 Images (`image_extractor.py`)

- Finds every `<img>`.
- Removes website noise (PDF icons, micro-icons under 45×45 px, site icons).
- Saves genuine images to `data/processed/images/<active|withdrawn>/<circular_id>/`.
- Records coordinates/size, surrounding text, and an optional description.
- Replaces the image tag in the DOM with an anchor: `[[IMAGE_REF: <image_id>]]`.

### 3.3 Tables (`table_extractor.py`)

- Ignores layout wrapper tables.
- Recognises real content tables.
- Unfolds merged cells (`rowspan`, `colspan`) into a full 2D grid.
- Creates three versions:
  - Markdown table (`table_markdown`)
  - Clean semantic HTML (`table_html`)
  - JSON rows (`table_json`)
- Replaces the table in the DOM with `[[TABLE_REF: <table_id>]]`.

### 3.4 Text cleaning (`text_cleaner.py`)

- Converts HTML to Markdown in reading order:
  - headings, paragraphs, lists, links, bold text, horizontal rules.
  - removes scripts/styles and PDF icon bars.
- For `HTML_COVER_PLUS_PDF`, extracts clean text from the PDF with PyMuPDF, page by page, removing page-number footers.
- For documents without HTML, creates a metadata card.

### 3.5 Assembly (`markdown_assembler.py`)

- Replaces every `[[TABLE_REF]]` with the Markdown table and a comment.
- Replaces every `[[IMAGE_REF]]` with a figure block and relative image link.
- Adds YAML frontmatter (metadata).
- Adds a WITHDRAWN warning banner for withdrawn documents.
- Writes atomically:
  - `data/processed/markdown/<active|withdrawn>/<doc_uid>.md`
  - `data/processed/json/<active|withdrawn>/<doc_uid>.json`

The JSON packet contains metadata, the full clean Markdown, plain text, paths, content hash, images and tables.

### 3.6 Loading into PostgreSQL (`pg_loader.py`)

Upserts, per document and in one transaction:

- `circulars` — one row per document (metadata + full clean Markdown).
- `circular_images` — images for that document.
- `circular_tables` — tables for that document (Markdown, semantic HTML, JSONB).
- `preprocessing_checkpoints` — status and content hash.

Existing rows for the same `doc_uid` are replaced, so re-running is safe (idempotent).

---

## 4. Step 3 — Text becomes chunks

Entry point: `run_pipeline.py`  
Code: `src/pipeline/chunking.py`

### 4.1 Why chunking is needed

- Embedding models and LLMs have token limits.
- A whole circular can be tens of thousands of tokens.
- Retrieval needs small, focused passages so the right rule/paragraph can be found without dragging the whole document.

### 4.2 Token counting

Chunk sizes are measured with the **same tokenizer as the embedding model** (`BAAI/bge-m3`), so "800 tokens" means exactly what the model sees.

Fallback order if the tokenizer cannot load:

1. Hugging Face `BAAI/bge-m3` tokenizer (exact)
2. `tiktoken` (`cl100k_base`, proxy)
3. Word/character heuristic

### 4.3 From Markdown to atomic units

The chunker reads enhanced Markdown and splits it into units that should not be broken casually:

| Unit kind | Example |
| :--- | :--- |
| `heading` | `## Penal Interest Rates...` |
| `prose` | A paragraph of text |
| `table` | A Markdown table (`| ... |`) |
| `formula` | Block between `$$ ... $$` |
| `image` | Block between `<!-- IMAGE_START ... -->` and `<!-- IMAGE_END ... -->` |

### 4.4 Handling oversized units

1. **Tables larger than the budget (800 tokens)** are split by **data rows**. Every part repeats the header and separator row so each part is still a valid Markdown table. The section heading gets `(table part i/n)`.
2. **Prose larger than the budget** is split by lines, then by sentence boundaries, then packed.
3. **Hard cap:** anything still too large is split by words. Formulas and image blocks are kept atomic.

### 4.5 Packing units into chunks

- Units are added to the current chunk until adding the next would exceed `CHUNK_MAX_TOKENS = 800`.
- When a chunk is full:
  - it is saved as a chunk,
  - the next chunk starts with an **overlap** taken from the previous chunk's prose only.
  - overlap length is `CHUNK_OVERLAP_TOKENS = 140` tokens, cut with the same tokenizer.
- If a single table/formula/image is bigger than the budget, it becomes its own chunk.
- Chunks are numbered **1..N per document** (`chunk_index`), not globally.
- Chunk ID format: `<doc_uid>_chunk_0001`, `_0002`, ...
- Chunk type:
  - `table` — only tables
  - `formula` — only formulas
  - `prose` — only prose/headings
  - `mixed` — combination of kinds
- Trailing prose chunks smaller than `CHUNK_MIN_TOKENS = 40` are dropped if earlier chunks exist; non-prose chunks are kept.

### 4.6 What each chunk stores

- `chunk_id`, `doc_uid`, `circular_id`, `lifecycle_status`, `year`
- `chunk_index` (1..N), `section_heading`, `chunk_type`
- `token_count`, `char_count`
- `chunk_text`
- `image_numbers` (which images appear inside)
- `content_sha256` (hash of `chunk_text`)
- metadata JSONB

### 4.7 Where chunks are saved

- File for audit: `data/processed/chunks/<active|withdrawn>/<doc_uid>.jsonl`
- Database table: `circular_chunks` (delete old rows for the document, insert all new rows in a transaction).

### 4.8 Why overlap exists

Two consecutive chunks share about 140 tokens. This prevents a sentence/rule that sits on a boundary from being lost in one chunk. The overlap is also why retrieval avoids selecting **adjacent** chunks of the same document (they would duplicate the same text).

---

## 5. Step 4 — Chunks become vectors (embeddings)

Code: `src/pipeline/embeddings.py`

### 5.1 Model

- Model: `BAAI/bge-m3`
- Provider: local (`sentence-transformers`), free, no API key
- Dimension: **1024** numbers per chunk
- Revision: pinned commit `5617a9f61b028005a4858fdac845db406aefb181`
- Max sequence length configured: 1024 tokens
- Normalization: L2-normalized (`EMBED_NORMALIZE=1`)

### 5.2 What "embedding" means simply

The model reads the text and outputs a list of 1,024 numbers that represents its **meaning**. If two pieces of text mean similar things, their vectors point in similar directions. The direction is compared using cosine similarity.

### 5.3 Processing steps

1. Load model once, lazily, guarded by a lock.
2. Check that the model's actual output dimension equals `EMBED_DIM` (1024). If not, stop — never mix vectors of different sizes.
3. Resolve the actual model commit hash and record it as `embedding_revision`.
4. For each chunk, build a cache key:
   `<model>|rev=<revision>|dim=<dim>|<content_sha256>`
5. Look in the SQLite cache (`data/processed/checkpoints/embedding_cache.sqlite`).
   - If found, reuse the vector.
   - If missing, add the chunk to the pending batch.
6. Deduplicate pending chunks by content hash.
7. Encode in batches of `EMBED_BATCH_SIZE = 16`.
8. Validate each vector: correct length (1024), all finite numbers.
9. Store the vector in the cache and in the database.

### 5.4 Provenance columns saved with every vector

| Column | Example | Purpose |
| :--- | :--- | :--- |
| `embedding_model` | `BAAI/bge-m3` | Prevents mixing different models |
| `embedding_dim` | `1024` | Prevents mixing different dimensions |
| `embedding_revision` | commit hash | Reproducibility |
| `embedded_at` | timestamp | Freshness/audit |

### 5.5 Why provenance matters

A vector from model A and a vector from model B are not comparable even if both are 1024 numbers. Retrieval checks that stored provenance matches the query embedder; if not, it refuses to start.

---

## 6. Step 5 — How data is saved in PostgreSQL + pgvector

### 6.1 The `circular_chunks` table

Each row is one chunk with its text, metadata, search fields and embedding.

Important columns:

| Column | Type / purpose |
| :--- | :--- |
| `chunk_id` | Primary key (`<doc_uid>_chunk_NNNN`) |
| `doc_uid` | Foreign key to `circulars` (deletes cascade) |
| `circular_id` | RBI page ID, used in citations |
| `lifecycle_status` | `ACTIVE` or `WITHDRAWN` |
| `year` | Year |
| `chunk_index` | Position inside the document (1..N) |
| `section_heading` | Nearest heading |
| `chunk_type` | `prose`, `table`, `formula`, `mixed` |
| `token_count`, `char_count` | Size information |
| `chunk_text` | The searchable text |
| `image_numbers` | JSON list of image numbers inside |
| `content_sha256` | Content hash |
| `embedding` | `vector(1024)` — the semantic vector |
| `embedding_model`, `embedding_dim`, `embedding_revision`, `embedded_at` | Provenance |
| `tsv` | Generated `tsvector` of `chunk_text` for keyword search |

Constraints and indexes:

- Primary key on `chunk_id`
- Unique constraint on `(doc_uid, chunk_index)`
- B-tree indexes on `doc_uid`, `circular_id`, `lifecycle_status`, `tsv` (GIN), `embedding` (HNSW cosine)
- `tsv` is a **generated stored column**:
  `to_tsvector('english', chunk_text)`

### 6.2 How chunks are inserted

During Stage 3, for each document:

1. `repository.replace_chunks(conn, doc_uid, rows)` deletes existing chunks for that document and inserts all new chunks in one transaction.
2. After embedding, `repository.set_embeddings(conn, updates, meta)` updates each chunk row:
   - `embedding = '<vector literal>'::vector`
   - `embedding_model`, `embedding_dim`, `embedding_revision`
   - `embedded_at = NOW()`
3. Commit once after the batch of updates.

The vector literal is formatted like `[0.0123,-0.0456,...]` and cast to `vector` by PostgreSQL.

### 6.3 What else is saved in PostgreSQL

| Table | What it holds |
| :--- | :--- |
| `circulars` | One row per circular (metadata + clean Markdown) |
| `circular_chunks` | Chunks + embeddings + text search column |
| `circular_images` | Images found in preprocessing |
| `circular_tables` | Tables found in preprocessing (Markdown, HTML, JSON) |
| `image_extractions` | Per-image extraction attempts/status/boundaries |
| `pipeline_stages` | Latest stage per document + counters |
| `pipeline_stage_runs` | Every stage attempt with timing/errors |
| `preprocessing_checkpoints` | Preprocessing state |
| `chat_conversations` | UI conversations |
| `chat_messages` | UI messages, citations, evidence, metadata |

### 6.4 Why PostgreSQL + pgvector

- PostgreSQL stores structured metadata and text in the same database as the vectors.
- One SQL query can filter (`lifecycle_status = 'ACTIVE'`), join (`circulars`), rank and limit results.
- `pgvector` supports vector similarity operators (`<=>` cosine distance) and index types like HNSW.
- No separate vector database is needed.

---

## 7. Step 6 — What "indexing" means in this project

An **index** is a helper data structure that makes search fast without scanning everything.

### 7.1 Keyword index: `tsv` + GIN

- Each chunk's `chunk_text` is converted to a `tsvector` (a sorted list of normalized word stems with positions).
- Example: "scheduled commercial banks" becomes stems like `'schedul'`, `'commerci'`, `'bank'`.
- PostgreSQL stores this in the generated column `tsv`.
- A **GIN index** (`idx_chunks_tsv`) makes checking "which chunks contain these lexemes?" fast.
- Query: `c.tsv @@ to_tsquery('english', 'lcr | liquid | ...')`.

### 7.2 Vector index: HNSW

- HNSW (Hierarchical Navigable Small World) is a graph-based approximate nearest-neighbour index.
- Created with:
  ```sql
  CREATE INDEX idx_chunks_embedding_hnsw
  ON circular_chunks USING hnsw (embedding vector_cosine_ops);
  ```
- It lets pgvector find similar vectors quickly as the corpus grows.
- **Current practical note:** with only 2,744 ACTIVE chunks, PostgreSQL plans the vector query as an exact scan + sort (about 60–100 ms), which guarantees exact top results. HNSW remains in place for future growth.
- The vector search SQL is written so both exact and index plans return correct ACTIVE-filtered results.

### 7.3 Structured index: in-memory identity index

- At engine start, `load_index(conn)` reads the ~700-row `circulars` table and builds dictionaries:
  - `active_by_circular`: `circular_id → DocMeta`
  - `active_by_short_ref`: short RBI reference `RBI/2024-2025/101` (normalized without spaces) → DocMeta
  - `active_by_full_ref`: normalized full `circular_number` → list of DocMeta
  - `withdrawn_by_circular` / `withdrawn_by_ref`: used only for identity validation.
- This is an in-memory lookup index; structured queries need no SQL round-trip.

### 7.4 Other indexes/caches

- B-tree indexes on `doc_uid`, `circular_id`, `lifecycle_status` for filters and joins.
- Unique index on `(doc_uid, chunk_index)` for ordering/constraint.
- SQLite embedding cache for vectors (not search, just reuse).
- `pipeline_stages`/`pipeline_stage_runs` indexes for stage history.

---

## 8. Step 7 — A question arrives: the retrieval pipeline step by step

Entry point for debugging: `run_retrieval.py`  
Implementation: `src/retrieval/pipeline.py`, `search.py`, `reranker.py`, `identity.py`, `config.py`  
UI: `ui/answer_service.py` calls the same engine.

High-level flow:

```
Question
  │
  ├─ extract structured keys (circular_id / RBI reference)
  ├─ embed question with local BGE-M3
  │
  ├─ vector_search   (top 50 ACTIVE)
  ├─ fts_search      (top 50 ACTIVE)
  └─ structured_lookup (exact circular id / reference → first 2 chunks)
  │
  ▼
RRF fusion (k = 60, structured boost)
  │
  ▼
Diversify + pick top 12 candidates (max 3 per circular)
  │
  ▼
Local cross-encoder rerank (BAAI/bge-reranker-base, scores 0..1)
  │
  ▼
Final selection: gate >= 0.10, max 2 per circular, no duplicate hash,
                 no adjacent chunks, max 6 final chunks
  │
  ▼
Attach identity verdict, scores, metadata → evidence[]
```

### 8.1 Safety checks before searching

On engine startup:

1. Connect to PostgreSQL.
2. Load the identity index from `circulars`.
3. Load lexeme document frequencies from `circular_chunks.tsv` (`ts_stat`).
4. Check stored embedding provenance:
   - every embedded chunk must match configured `EMBEDDING_MODEL` and `EMBED_DIM`
   - else raise an error instead of mixing vector spaces.
5. After the embedder loads, compare its concrete revision with stored revision(s); mismatch is a hard error.

### 8.2 Embedding the question

- The question text is embedded with the **same local BGE-M3 model** and revision as the chunks.
- Input: one question, normalised. Output: one 1024-d vector.
- This vector is used only for semantic similarity search.

### 8.3 Scope filter

Every SQL search explicitly restricts to ACTIVE:

```sql
s.lifecycle_status = 'ACTIVE'
AND c.lifecycle_status = 'ACTIVE'
```

WITHDRAWN chunks are never candidates, never reranked, never cited.

---

## 9. Step 8 — Search method A: structured lookup

### When it triggers

The question itself contains an explicit identifier, for example:

- `circular 12836`
- `circular_id=12776`
- `Id=12776`
- `RBI/2024-2025/101`
- `Ref.No.DoS.CO...`

`extract_query_keys(question)` uses regular expressions to pull out:

- `circular_ids` (4–6 digit numbers after patterns like "circular", "Id=")
- `references` (strings like `RBI/2024-2025/101` or `Ref.No...`)

### How it resolves

1. **Circular ID:** direct lookup in `index.active_by_circular`.
2. **Reference:**
   - first try short reference dictionary (`active_by_short_ref`)
   - then normalise the reference (uppercase, remove `Ref.No.`, remove `RBI/YYYY-YYYY/NNN` grade prefix, remove separators) and search `active_by_full_ref` with containment matching.
3. Only ACTIVE documents are in the lookup dictionaries (withdrawn twins kept separately only for identity validation).

### What it returns

`structured_lookup` returns matching document metadata (one item per document). In `_fuse`, the pipeline then:

- adds a **structured boost** to any candidate chunks already in the fused set that belong to those documents;
- if a structured-matched document has no candidate chunk yet, fetches its **first 2 chunks** (`fetch_doc_chunks`, ordered by `chunk_index`) and inserts them with a high RRF score (`top_rrf + boost`).

### Why structured lookup exists

A circular's own body rarely repeats its own `circular_id` or reference number. Pure semantic or keyword search can miss the exact circular when the user asks "What does circular 12836 say?". Structured lookup guarantees an explicit ID/reference resolves to the right ACTIVE document, and these matches are exempt from the low rerank gate.

### How its score works

Structured matches do not get a cosine or keyword score. They get:

- a flag `structured = true`
- an RRF boost = `RETRIEVAL_STRUCTURED_BOOST / (rrf_k + 1)` (default `1.0 / 61 ≈ 0.01639`)
- and after fusion, they are placed at the front in reranking/selection.

---

## 10. Step 9 — Search method B: semantic vector search

### What it does

Finds chunks whose **meaning** is close to the question, even if the exact words differ.

Examples:

- Question: "How much liquid assets must banks maintain?" → vector similarity can match chunks about "Liquidity Coverage Ratio (LCR)" even if the phrase "liquid assets" is not repeated.
- Question: "What is the penalty for reserve shortfalls?" → matches "penal interest rates on shortfalls in reserve requirements".

### SQL logic (`vector_search`)

```sql
SELECT ...,
       1 - (c.embedding <=> %s::vector) AS score
FROM circular_chunks c
JOIN circulars s ON s.doc_uid = c.doc_uid
WHERE s.lifecycle_status = 'ACTIVE'
  AND c.lifecycle_status = 'ACTIVE'
  AND c.embedding IS NOT NULL
  AND c.embedding_model = %s
  AND c.embedding_dim = %s
ORDER BY c.embedding <=> %s::vector
LIMIT %s;
```

- `<=>` is pgvector's cosine **distance** (0 = identical direction, 2 = opposite).
- `1 - distance` is cosine **similarity**.
- Because vectors are L2-normalised, cosine similarity = dot product.
- Filter by model and dimension ensures only compatible stored vectors participate.
- `LIMIT` = `RETRIEVAL_VECTOR_K` (default **50**).

### Score meaning

- Cosine similarity is a relative measure between the question vector and chunk vector.
- With normalized vectors it lies in `[-1, 1]` mathematically; in practice relevant matches are positive, and values near 0 or negative are unrelated.
- The raw vector score is **not** directly comparable to keyword weights or rerank probabilities; it is used for ranking within the vector branch and later for confidence only when the reranker is disabled.

### Why top 50?

- Retrieval is recall-oriented at this stage. We want to catch the right chunk even if it is rank 20 by cosine similarity.
- 50 is small enough to be fast (milliseconds on 2.7k chunks) and large enough to give the reranker diverse candidates.
- Reranker and final gates then improve precision.

---

## 11. Step 10 — Search method C: keyword / full-text search

### What it does

Finds chunks containing the actual words (stems) from the question. This is crucial when the question includes a rare technical term, a number, or a scheme name that vector search might blur.

### Why not use PostgreSQL `ts_rank_cd` directly?

`ts_rank_cd` does not use document-frequency weighting (IDF), so common phrase words like "scheduled commercial banks" could dominate and push down a rare term like `LCR`. The project therefore computes its own **IDF-weighted coverage score**.

### Step by step (`fts_search`)

1. **Convert the question to lexemes** using PostgreSQL:
   ```sql
   SELECT tsvector_to_array(to_tsvector('english', <question>));
   ```
   This removes stop words and stems words (e.g., "requirements" → "requir"). Deduplicate and sort.

2. **Load document frequencies once at engine start** (`load_lexeme_df`):
   ```sql
   SELECT word, ndoc FROM ts_stat(
     'SELECT tsv FROM circular_chunks WHERE lifecycle_status = ''ACTIVE'' AND tsv IS NOT NULL'
   );
   ```
   `ndoc` = number of ACTIVE chunks containing that lexeme. Also record total ACTIVE chunk count `N`.

3. **Choose query terms**:
   - `max_df = max(50, int(0.15 * N))` — a term is "distinctive" if it appears in at most 15% of active chunks (minimum threshold 50 chunks).
   - If at least one distinctive term exists, search only those terms; otherwise use all question lexemes.
   - Example: for "What are the LCR requirements for scheduled commercial banks?", the rare term `lcr` survives while `bank` may be considered too common.

4. **Compute IDF weight for each query term**:
   ```
   idf(term) = log( (N - df + 0.5) / (df + 0.5) + 1 )
   ```
   - Rare term (`df` small) → higher weight.
   - Common term (`df` large) → lower weight.
   - Never zero; terms that do not appear get a small baseline.

5. **Build an OR query** of quoted lexemes:
   `'lcr' | 'requir' | ...`

6. **Fetch candidate pool through GIN**:
   ```sql
   SELECT ..., ts_rank_cd(c.tsv, to_tsquery('english', %s), 0) AS rank_cd,
          tsvector_to_array(c.tsv) AS lexemes
   FROM circular_chunks c JOIN circulars s ON s.doc_uid = c.doc_uid
   WHERE s.lifecycle_status='ACTIVE' AND c.lifecycle_status='ACTIVE'
     AND c.tsv @@ to_tsquery('english', %s)
   ORDER BY rank_cd DESC, c.chunk_id
   LIMIT %s;
   ```
   - `pool = max(200, k * 4)`; with `k = 50`, pool = **200** chunks.
   - `rank_cd` is used only to choose which 200 matching chunks to fetch first and as a tie breaker.

7. **Score each fetched chunk by IDF-weighted coverage**:
   ```
   score(chunk) = sum of idf(term) for every selected query term present in chunk's lexemes
   ```
   This is coverage of the query terms; it is **not** normalized to 0..1. A chunk matching all rare terms scores higher than one matching one common term.

8. **Final ordering in this branch:** descending score, then descending `rank_cd`, then `chunk_id`. Return top `k = 50`.

### Score meaning

- A **relative lexical score** (sum of IDF weights of matched query terms), not a probability.
- Higher means the chunk covers more distinctive question terms.
- It can be close to 0 if only very common terms match, or higher when multiple distinctive terms match.

### Why keyword search complements semantic search

- Semantic search handles paraphrases and concepts.
- Keyword search nails exact names, abbreviations, numbers, circular numbers, thresholds, scheme names.
- Together they cover both "meaning" and "exact wording".

---

## 12. Step 11 — Combining the three searches with RRF

The three branches produce lists with **different score scales**:

- vector similarity (cosine-like, around -1..1)
- keyword IDF coverage (unbounded relative sum)
- structured matches (no score; deterministic flag)

You cannot fairly add 0.42 cosine + 12.7 IDF + 0.0169 boost directly. The project uses **Reciprocal Rank Fusion (RRF)** so only **ranks** matter, not raw scale.

### 12.1 RRF formula

For each ranked list:

```
contribution = 1 / (k + rank)
```

where `k = RETRIEVAL_RRF_K = 60`, and `rank` starts at 1.

Example with two lists:

| Chunk | Vector rank | FTS rank | Vector contrib. | FTS contrib. | RRF total |
| :--- | ---: | ---: | ---: | ---: | ---: |
| A | 1 | — | 1/61 = 0.01639 | 0 | 0.01639 |
| B | 3 | 1 | 1/63 = 0.01587 | 1/61 = 0.01639 | **0.03226** |
| C | — | 2 | 0 | 1/62 = 0.01613 | 0.01613 |

B appears in both lists, so it gets summed and rises to the top.

### 12.2 Structured boost

- For every fused candidate whose document matches a structured lookup, add:
  `structured_boost / (rrf_k + 1)` (default `1.0 / 61 ≈ 0.01639`) and mark `structured=true`.
- For structured-matched documents with no existing fused chunk, fetch their first 2 chunks and give them `top_rrf + boost` so they lead the list.
- This is added **in RRF space**, so it is fair relative to rank contributions.

### 12.3 Result of fusion

- Union of unique chunks from all branches, each with:
  - `vector_rank`, `vector_score`
  - `fts_rank`, `fts_score`
  - `rrf` (sum of rank contributions + optional boost)
  - `structured` flag
- Sorted by `rrf` descending.

### 12.4 Important note on score comparison

- RRF scores are very small numbers (e.g. 0.016–0.05). They are **not** relevance probabilities and are not shown as confidence.
- RRF is only used to order candidates for reranking.
- Confidence comes from the reranker (or vector top score only when reranker is off).

---

## 13. Step 12 — Reranking with a local cross-encoder

### 13.1 Why a reranker

Vector similarity compares the question vector and chunk vector independently. A cross-encoder reads the **question and chunk together** and judges relevance more accurately. It is slower, so it only runs on a small shortlist.

Model: local `BAAI/bge-reranker-base` on CPU, no API key, no network at query time.

### 13.2 What candidates enter reranking

From fused candidates (RRF order):

1. Structured matches first.
2. Then non-structured candidates.
3. Diversity cap: at most `RETRIEVAL_CANDIDATE_MAX_PER_CIRCULAR = 3` chunks per circular.
4. Stop when the pool reaches `RETRIEVAL_RERANK_CANDIDATES = 12`.

Why 12?

- Cross-encoder scoring is CPU-heavy; 12 pairs keep latency reasonable.
- 12 gives enough coverage while still allowing the final selection to pick 6.
- Diversity cap prevents one long circular from filling all 12 slots.

### 13.3 How each pair is built

For each candidate chunk:

1. Remove YAML front matter from `chunk_text` (`strip_front_matter`).
2. Prefix with:
   - circular `title`
   - `section_heading` (if different from title)
3. Take at most `RETRIEVAL_RERANK_MAX_CHARS = 1000` characters total.
   - This keeps CPU cost low while including title + heading + beginning of text.

### 13.4 Scoring

- `reranker.score(question, texts)` calls the cross-encoder's `predict`.
- Output is normalized to 0..1:
  - BGE reranker already has a Sigmoid head → values are probabilities (0..1).
  - If a model has no sigmoid activation (raw logits), the code applies its own sigmoid.
- Each candidate gets a `rerank` score.
- Sorted by `rerank` descending.
- Structured matches are then moved back to the front (because exact ID/reference matches should lead even if the cross-encoder scores the body low — a circular body rarely repeats its own ID).

### 13.5 Reranker score meaning

- `0..1` relevance probability for `(question, title + section + chunk prefix)`.
- Used for:
  - the relevance gate (default minimum **0.10**)
  - final ordering
  - `confidence` (top reranker score)
  - `strength` label (`strong` if ≥ 0.50)

### 13.6 What if reranking is disabled?

- `--no-rerank` or `RETRIEVAL_RERANK=0`:
  - no cross-encoder call
  - ordered list is the diversified RRF/fused order (structured first)
  - `rerank` scores are `null`
  - confidence = top vector score among selected
  - found gate = `RETRIEVAL_MIN_VECTOR_SCORE = 0.30` (or structured match)
  - fewer latency costs, lower precision in practice.

---

## 14. Step 13 — Final selection and safety gates

From the reranked (or fused, if no reranker) list, `_select()` builds final evidence.

### 14.1 Filter chain

1. **Relevance gate (when reranker on):**
   - Drop chunks with `rerank < RETRIEVAL_MIN_RERANK_SCORE` (default **0.10**).
   - **Structured matches are exempt** (exact quoted ID/reference).
2. **Diversity cap:**
   - At most `RETRIEVAL_MAX_PER_CIRCULAR = 2` chunks per `circular_id`.
   - This prevents one verbose circular from taking all slots and gives the model multiple sources.
3. **Duplicate content:**
   - Drop chunks whose `content_sha256` was already selected.
4. **Adjacent chunk rule:**
   - If `RETRIEVAL_AVOID_ADJACENT = 1`, do not select a chunk whose `chunk_index` differs by 1 or less from an already selected chunk of the same document.
   - Reason: chunks overlap by ~140 tokens; adjacent chunks would duplicate the same text in the context.
5. **Final limit:**
   - Stop at `RETRIEVAL_FINAL_K = 6` chunks.

### 14.2 Ordering of final evidence

The order follows the ranked list after rerank (or fused order without rerank) with structured matches at front. The final evidence order is what gets `[1]`, `[2]`, ... in the prompt.

### 14.3 `found`, `confidence`, `strength`

| Field | With reranker | Without reranker |
| :--- | :--- | :--- |
| confidence | highest `rerank` among selected (or 0 if none) | highest vector score among selected |
| found | selected non-empty AND (top rerank ≥ 0.10 OR any structured) | selected non-empty AND (any structured OR top vector ≥ 0.30) |
| strength | `strong` if found and confidence ≥ 0.50; `moderate` if found; `weak` otherwise | same rule using its confidence |

### 14.4 Warnings

- `no_candidates` — nothing matched.
- `quoted_reference_not_found` — user quoted an ID/reference not found in ACTIVE catalogue (note: it might exist only in WITHDRAWN).
- `identity_mismatch` — ACTIVE/WITHDRAWN twin validation anomaly (currently 0 anomalies).

---

## 15. Step 14 — Evidence assembly and confidence

`_to_evidence()` converts each selected hit into the final evidence object:

- `chunk_id`, `doc_uid`, `circular_id`
- `circular_number`, `rbi_circular_no`, `title`, `year`, `issue_date`, `department`
- `section_heading`, `chunk_type`, `chunk_index`, `token_count`
- `text` — `strip_front_matter(chunk_text)`
- `scores`: vector, fts, rrf, rerank (rounded to 4 decimals)
- `identity`:
  - `has_withdrawn_twin`
  - `verified` (true if no twin, or twin classified `same_circular` / `same_circular_unverified`)
  - `classification` (`same_circular`, `no_withdrawn_twin`, etc.)
  - `twin_doc_uid`, `twin_reference`, `reference_match`

### 15.1 How the evidence is formatted for the LLM

`format_context(result)` creates:

```
[1] circular_id=12776 | reference=RBI/2024-2025/111 | title=... | section=... | chunk=active_12776_chunk_0001
<chunk text>

[2] circular_id=... | ...
<chunk text>
```

### 15.2 Table enrichment (answer layer)

Some chunks contain a marker like:

```html
<!-- TABLE: active_13744_tbl_01 | rows=... cols=... merged=... -->
```

but the table body may be in `circular_tables` instead of the retrieved chunk. Before sending context to the LLM, `run_answer_generation._enrich_evidence_tables` / the UI's `AnswerService`:

1. Finds table IDs in each evidence chunk (`<!-- TABLE: <table_id> -->`).
2. Queries `circular_tables` for that table **only if it belongs to the same ACTIVE document**.
3. If the Markdown table body is not already present in the chunk text, appends it with a note:
   `[Table content retrieved from circular_tables for <table_id> — same ACTIVE circular, same evidence item]`.
4. Records enrichment details in `table_enrichments`.

This does not alter the original saved `retrieval.evidence` in batch records; it only affects the context given to the LLM (and is recorded).

### 15.3 Why evidence carries provenance and scores

- Auditable answers: every answer can be traced to chunks and circulars.
- Debugging: you can see which branch found each chunk (vector/FTS/structured) and the scores.
- UI displays citations and collapsible evidence with scores.

---

## 16. Step 15 — Answer generation with the LLM

Code:

- Batch: `run_answer_generation.py`
- UI: `ui/answer_service.py` (reuses the same prompt and validation functions from `run_answer_generation.py`)

### 16.1 When no evidence is returned

If retrieval returns zero evidence:

- No LLM call is made (saves cost/latency).
- A deterministic refusal is saved:
  - `answer_status = "insufficient_evidence"`
  - `answer = "No relevant ACTIVE RBI circular evidence was retrieved for this question, so I cannot answer it from the active corpus."`
  - `citations = []`
  - `generation_status = "completed"`

### 16.2 The strict grounded prompt

**System prompt rules (summary):**

1. Answer ONLY from the provided ACTIVE RBI circular evidence block.
2. Never use outside knowledge, memory or assumptions.
3. If evidence is missing/weak/insufficient, set `answer_status = "insufficient_evidence"` and briefly say what is missing.
4. Never quote withdrawn content as active content.
5. Every factual statement must be supported by evidence; cite every evidence item used.
6. Copy numeric values, dates, units, reference numbers, circular IDs, chunk IDs and section headings EXACTLY.
7. Keep answer concise, accurate and directly responsive.

**Required JSON output shape:**

```json
{
  "answer_status": "answered" or "insufficient_evidence",
  "answer": "answer text or refusal reason",
  "citations": [
    {
      "evidence_number": 1,
      "circular_id": "exact circular_id from evidence",
      "reference": "exact reference shown",
      "chunk_id": "exact chunk ID shown",
      "section": "exact section shown",
      "quote": "optional short verbatim supporting quote"
    }
  ]
}
```

**User prompt:**

```
Question:
<user question>

ACTIVE RBI CIRCULAR EVIDENCE:
<context block>

Return the JSON object only.
```

### 16.3 Provider A — Gemini API

- Library: `google-genai`
- Model default: `gemini-2.5-flash` (configurable via `ANSWER_MODEL` or `--model`; UI also lists `gemini-2.5-pro`).
- Keys: `GEMINI_KEYS` comma-separated, rotated round-robin; failures classify into auth/rate/network/server/blocked; cooldowns/disabling; no key values logged (only aliases like `gemini_key_1`).
- Config: temperature `0.0`, `max_output_tokens=4096`, `response_mime_type="application/json"`.
- Response handling:
  - extracts text, checks finish/block reasons
  - parses JSON (`_parse_json_object` handles fences and finds embedded JSON object if model adds stray text)
  - normalises `answer_status`, `answer`, `citations`
  - malformed/blocked responses become recorded failures, not crashes.

### 16.4 Provider B — local Ollama model (UI)

- Endpoint: `OLLAMA_BASE_URL` default `http://localhost:11434`, endpoint `/api/chat`.
- Default recommended model: `qwen2.5:7b` (UI lists installed general models such as `llama3.1:8b` and `mistral:7b`; coding/medical models hidden by default).
- Request:
  - same system and user prompt
  - `stream: false`
  - `format`: JSON schema for the answer object (fallback to plain `"json"` if server returns 400)
  - `options`: `temperature=0.0`, `num_ctx=12288`, `num_predict=4096`, `seed=42`
  - `keep_alive=15m`
  - timeout 600s default.
- Response:
  - parse content JSON using the same parser/normalizer
  - usage and timing metadata saved
  - local requests serialized so one CPU/GPU does not run multiple slow calls at once.
- Errors (Ollama down, model missing, timeout, malformed JSON) become visible error messages saved in the chat.

### 16.5 Why temperature 0.0 and exact copying

- Deterministic answers; fewer random variations.
- Regulatory facts (percentages, dates, thresholds) must be copied exactly from evidence.
- JSON mode/schema makes automated citation validation reliable.

### 16.6 Gemini vs local model — practical difference

| Aspect | Gemini | Local Ollama |
| :--- | :--- | :--- |
| Speed | Fast (seconds) | Slower on CPU (tens of seconds to minutes) |
| Cost | API usage / quota | Free after model download |
| Privacy | Sends question + evidence to Google | Stays on your machine |
| Quality | Very strong instruction/JSON following | Good with `qwen2.5:7b`, but may make formatting mistakes |
| Requirement | `GEMINI_KEYS` | Ollama installed/running with model |

Both receive the **same retrieved evidence** and the **same prompt**, so retrieval is identical; only final text generation differs.

---

## 17. Step 16 — Citation validation and saving answers

### 17.1 Citation validation (`_validate_citations`)

Each citation returned by the model is checked against retrieved evidence:

- Match by `chunk_id` if present, otherwise by `evidence_number`.
- Must have:
  - valid `evidence_number` matching evidence index
  - `chunk_id` equal to that evidence chunk's ID
  - `circular_id` equal to evidence circular ID
  - `reference` (if provided) matching `rbi_circular_no` / `circular_number`
  - `section` (if provided) matching `section_heading`
- Output per citation:
  - `raw`: what model said
  - `valid`: true/false
  - `errors`: list of mismatch reasons
  - `resolved`: canonical values from actual evidence
- Summary:
  - `provided`, `valid`, `invalid`, `has_citations`, `all_valid`, `answered_without_citations`.
- In the UI, citations are flattened for display with `valid` flag. Local model answers sometimes have a field mismatch (for example section "2" vs full heading) and are shown with an invalid marker — this is transparent, not hidden.

### 17.2 Where batch answers are saved

`run_answer_generation.py` appends immediately after each question:

- `data/processed/answer_generation/<model>_answers.jsonl` — full record:
  - question, config, retrieval evidence, context, prompt, context hash
  - answer, answer_status, citations (validated), citation_validation
  - generation metadata (provider, model, usage, response meta, latency)
  - table enrichments, timings, error/failure stage
- `data/processed/answer_generation/<model>_answers_summary.csv` — flat summary row.
- Resume skips completed/blocked rows, retries failed rows unless `--skip-failed`.

Current file has 11 completed records (`Q001`–`Q011`, all answered).

### 17.3 Where UI answers are saved

Every UI chat request saves:

- `chat_conversations` — one row per conversation (created on first message; title = first question).
- `chat_messages` — two rows per turn:
  - `role='user'`: question, provider, model
  - `role='assistant'`: answer, answer_status, generation_status, provider, model, citations JSONB, evidence JSONB, retrieval_meta, generation_meta, error, latency_ms.
- Existing batch JSONL answers are imported into the same tables on first startup (idempotently, keyed by source metadata).

---

## 18. Step 17 — Chat UI and database persistence

### 18.1 Request flow

```
Browser (index.html + app.js)
   POST /api/chat {question, provider, model, conversation_id?}
        │
        ▼
ui/server.py → ui/answer_service.py
   ├─ RetrievalEngine.retrieve(question)
   ├─ _enrich_evidence_tables(engine.conn, result)
   ├─ format_context(...)
   ├─ Gemini or Ollama generation
   ├─ normalize + validate citations
        │
        ▼
ui/store.save_exchange(...)
   ├─ create/find conversation
   ├─ insert user message
   ├─ insert assistant message (answer + citations + evidence + metadata)
   └─ update conversation updated_at / last model
        │
        ▼
JSON response {conversation, messages, answer, saved}
        │
        ▼
Browser renders answer, citations, evidence, timing; sidebar refreshes
```

### 18.2 Model selection

- `GET /api/models` returns:
  - Gemini models (if keys configured, else marked unavailable)
  - local Ollama models (filtered to general models; `qwen2.5:7b` recommended)
- The top-right dropdown in UI selects provider + model. Selection is stored in browser localStorage and sent with each `/api/chat` request.

### 18.3 Status and health

- `/api/health` reports DB connectivity, number of conversations, whether local retrieval models are loaded/warming, Gemini key count, Ollama availability.
- UI polls while retrieval is warming, then shows `ready`.

### 18.4 UI storage verification

```sql
SELECT conversation_id, title, last_provider, last_model, updated_at
FROM chat_conversations ORDER BY updated_at DESC;

SELECT role, COUNT(*) FROM chat_messages GROUP BY role;

SELECT content, answer_status, provider, model, citations
FROM chat_messages WHERE role='assistant' ORDER BY seq DESC LIMIT 1;
```

---

## 19. How scores are normalized, ranked and compared (summary)

| Stage | Score produced | Range / type | Normalized? | Used for |
| :--- | :--- | :--- | :--- | :--- |
| Vector search | `1 - (embedding <=> query)` cosine similarity | approx -1..1 (relative) | Vectors themselves L2-normalized; similarity not rescaled | Rank within vector branch; fallback confidence without reranker |
| Keyword search | sum of IDF weights of matched distinctive query terms | relative, not fixed 0..1 | No; IDF formula weights rare terms naturally | Rank within keyword branch |
| Keyword pre-sort | `ts_rank_cd` | PostgreSQL rank heuristic | No | DB fetch order/tie-break only |
| Structured lookup | no fuzzy score; deterministic ID/reference match | boolean + RRF boost | n/a | Guarantee exact circular is included; exempt from rerank gate |
| RRF fusion | `Σ 1/(k+rank)` + structured boost | small positive (e.g. 0.016–0.05) | Not a probability; rank-based | Order candidates for reranking |
| Cross-encoder rerank | probability from sigmoid (BGE head or applied sigmoid) | 0..1 | Yes (sigmoid) | Relevance gate, final ordering, confidence, strength |
| Confidence | top rerank (or top vector if no rerank) | 0..1 when rerank on | yes | Strength label |
| Citation validation | valid/invalid + errors | boolean summary | n/a | Trust/display; not used in ranking |

### Ranking sequence in plain words

1. **Within each branch**, rank by its own score:
   - vector: cosine similarity descending
   - keyword: IDF-weighted coverage descending (tie: `rank_cd`, then `chunk_id`)
   - structured: deterministic list
2. **RRF** converts branch ranks into a common small score; sum for duplicate chunks; add structured boost; sort descending.
3. **Diversify** the RRF list (max 3 per circular) to 12 candidates.
4. **Cross-encoder** gives each candidate a 0..1 probability; sort descending; move structured matches to front.
5. **Gates + selection** drop low scores, enforce max 2 per circular, no duplicate hashes, no adjacent chunks; take top 6.
6. **Final evidence order** = selection order; numbers `[1]..[6]` in prompt follow this order.

### Why normalization is not applied across the three branches

Because cosine similarity, IDF sums and RRF scores have different meanings and distributions. Normalizing them into the same 0..1 scale is arbitrary and can distort rankings. Using ranks (RRF) is a standard, robust way to combine heterogeneous search signals. The reranker then provides a true calibrated 0..1 relevance score for the shortlist.

---

## 20. How the number of chunks is decided

There are three different "chunk counts" in the pipeline — do not confuse them:

| Setting | Default | What it controls |
| :--- | ---: | :--- |
| `CHUNK_MAX_TOKENS` | 800 tokens | Size of each chunk when building the corpus (plus up to 140 overlap tokens) |
| `RETRIEVAL_VECTOR_K` / `RETRIEVAL_FTS_K` | 50 each | Candidates fetched from each search branch |
| `RETRIEVAL_CANDIDATE_MAX_PER_CIRCULAR` | 3 | Max candidates per circular before rerank |
| `RETRIEVAL_RERANK_CANDIDATES` | 12 | Candidates scored by reranker |
| `RETRIEVAL_FINAL_K` | **6** | Final evidence chunks given to the LLM |
| `RETRIEVAL_MAX_PER_CIRCULAR` | 2 | Max final chunks from one circular |
| `ANSWER_TOP_K` / CLI `--top-k` | 0 (use 6) | Override final evidence count for a request/run |
| `OLLAMA_NUM_CTX` | 12288 tokens | Local model context budget |

### 20.1 How 6 final chunks was chosen

1. **Token budget:** BGE-M3 chunks average about 867 tokens and max about 957 tokens (including overlap). Six chunks ≈ 5,200–5,600 tokens of evidence. Plus system prompt, question, citation JSON answer request and possible table enrichment (~1–3k tokens), total stays comfortably under the local model's 12,288-token context and far below Gemini's context.
2. **Coverage vs noise:** Most regulatory questions are answered by 1–3 authoritative paragraphs. Six chunks give room for multiple sections of the same circular and multiple related circulars without flooding the prompt.
3. **Diversity:** `max_per_circular=2` ensures at most two chunks come from any one circular; six chunks can therefore represent up to 3–6 distinct circulars.
4. **Avoid duplicates:** adjacent chunks are skipped, so the model does not receive overlapping copies of the same paragraph.
5. **Cost/latency:** Reranking is fixed at 12 candidates; final evidence size does not change reranker cost much, but increases LLM prompt tokens and latency/cost (especially local CPU). Six is a good balance.
6. **Safety:** more irrelevant chunks increase the chance the LLM picks a wrong fact or mixes conditions. The reranker gate (0.10) and diversity rules reduce that.
7. **Evaluation-driven:** `evaluation/qa_set.csv` and `run_retrieval.py evaluate` measure Recall@k, chunk hit and MRR; thresholds are provisional until the set has 30–50 verified questions. Six is the current baseline to tune against.

### 20.2 Why 50 candidates per branch and 12 for reranking

- **50 vector / 50 keyword:** enough recall without heavy SQL work on a 2,744-chunk active corpus. Vector search is milliseconds; FTS pool is 200.
- **RRF union:** can be larger than 50 (up to ~100+ unique chunks) but is cheap in memory.
- **12 rerank candidates:** cross-encoder on CPU needs ~12 pair evaluations; manageable. More would slow queries; fewer might miss the right chunk if RRF order is imperfect.
- **3 per circular before rerank:** prevents a circular with many similar chunks from occupying all 12 slots.

### 20.3 Why chunk size is 800 tokens with 140 overlap

- 800 tokens fits the 512–1024 target band and BGE-M3's 8192-token capability with plenty of safety; embedding max length is set to 1024.
- 140 tokens ≈ 17.5% overlap ensures boundary sentences stay searchable in both neighboring chunks.
- Maximum final chunk text including overlap is about 940 tokens (under 1024 max sequence length); verification confirmed max 957 in the current corpus and zero over 1024.

---

## 21. What happens if you increase or decrease the number of chunks

"Number of chunks" can mean either **chunk size (tokens per chunk)** or **final evidence chunk count (`final_k`)**. Both are discussed.

### 21.1 If you increase final evidence chunks (`final_k`, e.g. 6 → 10–12)

**What changes:**

- **More recall/coverage:** chances of including a relevant paragraph increase, especially for broad multi-part questions or answers needing several circulars.
- **More context to LLM:** prompt grows roughly linearly (~867 tokens per extra chunk). With table enrichment and local `num_ctx=12288`, 12 chunks may approach or exceed the local context limit → Ollama may truncate input or ignore later evidence. Gemini handles more but token cost/latency rise.
- **More noise/dilution:** more marginally relevant chunks (reranker scores closer to the 0.10 gate) compete for the LLM's attention; may increase hallucination/irrelevant detail or make citations scattered.
- **More duplicates risk:** mitigated by max 2 per circular and no adjacent chunks, but multiple chunks from the same circular at distant indices may still repeat context.
- **Slightly higher rerank/selection work** only if you also raise rerank candidates; final list itself costs no extra search.
- **UI becomes longer:** citations/evidence panel bigger but manageable.

**When to increase:**

- Complex comparison questions spanning several circulars.
- Evaluation shows `Recall@6` low but `Recall@10`/`Recall@12` high (right circular appears at rank 7–12).
- Using Gemini with generous context and wanting broader coverage for exploratory questions.

**How to do safely:** raise `RETRIEVAL_FINAL_K` (and possibly `RETRIEVAL_RERANK_CANDIDATES` to at least final_k × 2), keep `RETRIEVAL_MAX_PER_CIRCULAR` maybe 2–3, and raise `OLLAMA_NUM_CTX` if using local model. Re-run evaluation.

### 21.2 If you decrease final evidence chunks (`final_k`, e.g. 6 → 3–4)

**What changes:**

- **Faster and cheaper prompts:** fewer tokens to LLM, faster local generation, lower Gemini cost.
- **More focused/noise reduced:** model sees only strongest chunks; answers may be cleaner for simple lookup questions.
- **Lower recall:** questions needing facts from a second/third circular or several sections may become unanswerable or partially answered; citations may be missing; refusal rate may rise.
- **Stronger dependence on top ranks:** mistakes in ranking (right chunk at rank 5–6) now cause misses.
- **The gate still applies:** fewer selected can also mean no evidence → deterministic refusal.

**When to decrease:**

- Simple factoid QA where one paragraph suffices.
- Very tight context/cost constraints or using small local models with tiny context.
- Evaluation shows precision high and recall@3 ≈ recall@6 (extra chunks add no value).

### 21.3 If you increase chunk *size* (`CHUNK_MAX_TOKENS`, e.g. 800 → 1200–1500)

- Fewer chunks per document; more complete context inside each chunk; more tables kept whole.
- But: embedding model `max_seq_length=1024` (configured) would truncate a >1024-token chunk → the end of the chunk would not influence its vector. You must also raise `EMBED_MAX_SEQ_LENGTH` (up to model's 8192) and re-embed, which increases CPU/memory and embedding time.
- Larger chunks make retrieval less precise: one vector represents more unrelated text; fact matching gets diluted; reranker only sees first 1000 chars.
- More tokens per evidence chunk; fewer chunks fit context.
- **Not recommended** without re-embedding and evaluation.

### 21.4 If you decrease chunk *size* (e.g. 800 → 400–500)

- More chunks per document; retrieval can target finer passages; better precision for pinpoint facts and table rows.
- More chunks means higher index size, more embedding compute (though cache helps), and more chance of splitting a single rule across chunks; overlap still bridges some boundaries.
- The final `final_k=6` then covers fewer total tokens of source text (6 × ~450 = ~2700 tokens), so you may need to raise `final_k` to preserve coverage.
- Short fragments may lack context/heading context; tables/formulas may be split more often.
- Re-chunking + re-embedding + re-running evaluation needed.

### 21.5 Changes to candidate counts (vector_k / fts_k / rerank_candidates)

- Increasing vector_k/fts_k raises recall upstream but adds SQL/fusion work and may push true hits into the 12-candidate rerank pool only if diversity cap allows.
- Increasing rerank candidates improves chance of rescuing a low-RRF relevant chunk but raises CPU latency roughly linearly; decreasing risks missing it.
- Increasing max_per_circular allows more chunks from the same circular (useful for long master directions) but reduces source diversity.

### 21.6 Summary table

| Change | Recall | Precision / answer focus | Tokens / latency / cost | Main risk |
| :--- | :--- | :--- | :--- | :--- |
| ↑ final_k | ↑ | ↓ (more noise) | ↑ (LLM prompt, local latency) | Local context overflow / dilution |
| ↓ final_k | ↓ | ↑ | ↓ | Miss multi-source answers / higher refusal |
| ↑ chunk size | same/fewer chunks | ↓ precision | ↑ per chunk | Embedding truncation if > max_seq_length |
| ↓ chunk size | ↑ granular precision | needs ↑ final_k to keep coverage | more chunks/index | Splitting rules; heading loss |
| ↑ vector_k/fts_k | ↑ upstream recall | similar after rerank | slight ↑ search/fusion | Rerank pool cap still limits benefit |
| ↑ rerank_candidates | ↑ chance to rescue | ↑ if reranker good | ↑ CPU rerank | Slower queries |
| ↑ max_per_circular | coverage within one doc | ↓ source diversity | similar | One circular dominates prompt |

---

## 22. What is the ideal chunk number for this project and why

### Final evidence chunks given to the LLM

**Recommended working value: 6 (`RETRIEVAL_FINAL_K=6`), with max 2 chunks per circular.**

Why this is the right default:

1. Matches current corpus chunk size (~867 avg tokens) → ~5.2k evidence tokens, comfortably fitting both local 12k context and Gemini.
2. Gives room for 3–6 distinct circulars while preventing one document from overwhelming.
3. Empirical design rule: top 3–6 passages cover most single-topic regulatory questions; more chunks mostly add low-score noise.
4. Evaluation harness is set up to measure recall@5/6 and MRR; adjust only based on measured misses, not guesses.

**Practical tuning range:**

- **3–4 chunks:** best for simple single-fact lookups or very small local models.
- **6 chunks:** balanced default for general RBI Q&A.
- **8–10 chunks:** reasonable for complex multi-circular comparison questions, if using Gemini or a local model with ≥16k context; also raise `RETRIEVAL_MAX_PER_CIRCULAR` to 3 if answer needs multiple sections from same circular.
- **Above 12:** not recommended; evidence noise and context cost outweigh gains unless you add stronger compression/summarization.

**Rerank pool:** 12 candidates (2× final) is a good default; if final_k=10, consider rerank_candidates=20.
**Search branches:** 50 vector + 50 FTS + structured matches is appropriate for the current corpus (2.7k active chunks); as corpus grows to thousands/tens of thousands, keep or increase to 100 with a vector index plan.
**Chunk size:** 800 tokens with 140 overlap is well-suited to BGE-M3; keep unless evaluation shows pinpoint-fact misses caused by overly broad chunks. If reduced to 500–600, raise final_k to ~8 to preserve total evidence tokens.

Remember: "ideal" is empirical for a specific question set. Use `evaluation/qa_set.csv` (expand to 30–50 questions) and `run_retrieval.py evaluate --top-k ...` to choose based on Recall@k, MRR, chunk hit and refusal rate.

---

## 23. How keyword, semantic, mixed and structured queries flow through the system

All query types go through the **same pipeline**; the difference is which branches contribute candidates and win.

### 23.1 Pure keyword-style question

Example: `"LCR requirement scheduled commercial banks"` or `"Bank Rate 6.50 penal interest"`

- **Structured lookup:** likely no explicit ID/reference → no structured matches.
- **Vector search:** embeds the question; returns semantically related chunks based on cosine similarity.
- **Keyword search:** stems terms; `lcr` and `bank rate` may be rare, `bank` common; distinctive terms chosen; IDF coverage ranks chunks containing those exact terms highly; GIN finds them.
- **RRF:** chunks appearing in both branches get summed scores and rise to top.
- **Rerank:** cross-encoder scores top 12; relevant exact-term chunks usually score high.
- **Final evidence:** top 6; LLM answers with citations.

### 23.2 Pure semantic question

Example: `"How much cushion must banks hold to survive a 30-day liquidity stress?"`

- No exact circular ID/reference → structured empty.
- Query embedding captures the concept "liquidity stress cushion"; vector search finds LCR/liquidity chunks even if user did not write "LCR".
- Keyword branch may add some chunks if words like "liquidity" match, but semantic branch likely dominates.
- RRF + rerank combine; final evidence selected; answer cites the regulation.

### 23.3 Mixed question

Example: `"What does RBI/2024-2025/111 say about the Bank Rate revision?"`

- **Structured:** extracts `RBI/2024-2025/111`; resolves to circular 12776; structured boost; first 2 chunks injected.
- **Vector:** semantic match on Bank Rate revision.
- **Keyword:** exact terms `bank rate`, `revis`, `2024`, etc.
- RRF fuses; structured chunks lead; reranker scores all; selection keeps structured + best others; LLM gets exact circular chunks and cites `12776` / `active_12776_chunk_0001`.

### 23.4 Explicit circular ID question

Example: `"What does circular 12776 say?"`

- Structured lookup finds ACTIVE circular 12776 immediately; injects its first 2 chunks with top RRF and marks structured.
- Vector/keyword may return related chunks from other circulars.
- Structured chunks exempt from low rerank gate and placed first in evidence.
- Answer cites 12776.

### 23.5 Question about a withdrawn circular or non-existent circular

- If quoted circular ID/reference exists only in WITHDRAWN: structured lookup dictionary only has ACTIVE docs → no structured hit; warning `quoted_reference_not_found`.
- Vector/FTS are ACTIVE-only, so withdrawn twin chunks are never candidates.
- If no relevant ACTIVE evidence passes gate → deterministic refusal (`insufficient_evidence`).
- Answer never cites withdrawn text as current law.

### 23.6 Unanswerable / out-of-corpus question

Example: `"What is today's BSE Sensex closing level?"`

- Vector similarity low; keyword matches likely weak or absent; no structured match.
- Reranker scores low (<0.10 gate) or no candidates → evidence empty.
- `found=false`, strength weak; no LLM call; refusal saved with insufficient_evidence.

### 23.7 Follow-up / conversational question

The retrieval currently treats each question independently (no automatic history-based query rewriting). If you ask a follow-up like `"and the penalty?"`, retrieval searches using only those words. To get good results, write a self-contained follow-up (`"What is the penalty for reserve shortfall under circular 12776?"`). The UI stores full conversation history for display/persistence but does not feed prior messages into retrieval or answer generation.

---

## 24. Configuration settings that control retrieval and answers

These are all optional environment variables (defaults shown). They are read by `src/retrieval/config.py`, `run_answer_generation.py`, `ui/config.py`.

### 24.1 Retrieval candidate generation

| Setting | Default | Effect |
| :--- | ---: | :--- |
| `RETRIEVAL_VECTOR_K` | 50 | Vector candidates fetched. |
| `RETRIEVAL_FTS_K` | 50 | Keyword candidates fetched. |
| `RETRIEVAL_RRF_K` | 60 | RRF smoothing constant; larger = flatter contributions. |
| `RETRIEVAL_STRUCTURED_BOOST` | 1.0 | Added rank contribution for structured matches. |
| `RETRIEVAL_RERANK` | 1 | Turn local reranker on/off. |
| `RETRIEVAL_RERANK_MODEL` | `BAAI/bge-reranker-base` | Cross-encoder model. |
| `RETRIEVAL_RERANK_DEVICE` | `cpu` | Reranker device. |
| `RETRIEVAL_RERANK_BATCH` | 8 | Cross-encoder batch size. |
| `RETRIEVAL_RERANK_LOCAL_ONLY` | 1 | Never download/network reranker. |
| `RETRIEVAL_RERANK_CANDIDATES` | 12 | Shortlist size for reranker. |
| `RETRIEVAL_RERANK_MAX_CHARS` | 1000 | Characters per candidate passed to reranker. |
| `RETRIEVAL_CANDIDATE_MAX_PER_CIRCULAR` | 3 | Pre-rerank diversity cap. |
| `RETRIEVAL_FINAL_K` | 6 | Final evidence chunks to LLM. |
| `RETRIEVAL_MAX_PER_CIRCULAR` | 2 | Final diversity cap. |
| `RETRIEVAL_AVOID_ADJACENT` | 1 | Skip adjacent overlapping chunks. |
| `RETRIEVAL_MIN_RERANK_SCORE` | 0.10 | Relevance gate (structured exempt). |
| `RETRIEVAL_STRONG_RERANK_SCORE` | 0.50 | Strong-confidence threshold. |
| `RETRIEVAL_MIN_VECTOR_SCORE` | 0.30 | Gate when reranker off. |

### 24.2 Answer generation — batch and UI

| Setting | Default | Effect |
| :--- | :--- | :--- |
| `ANSWER_MODEL` / `GEMINI_ANSWER_MODEL` | `gemini-2.5-flash` | Default Gemini model. |
| `GEMINI_KEYS` | none | API keys (comma-separated). |
| `ANSWER_TEMPERATURE` | 0.0 | LLM randomness. |
| `ANSWER_MAX_OUTPUT_TOKENS` | 4096 | Max answer tokens. |
| `ANSWER_TOP_K` | 0 | Request-level override; 0 uses retrieval default 6. |
| `UI_TABLE_ENRICHMENT` | 1 | Append table bodies for table markers. |
| `OLLAMA_BASE_URL` / `OLLAMA_ANSWER_MODEL` | localhost / `qwen2.5:7b` | Local model endpoint/default. |
| `OLLAMA_NUM_CTX` / `OLLAMA_NUM_PREDICT` | 12288 / 4096 | Local context/output limits. |
| `OLLAMA_TIMEOUT_SECONDS` | 600 | Local request timeout. |

### 24.3 CLI overrides

- `run_retrieval.py ask ... --top-k N` changes final evidence count.
- `run_retrieval.py ask ... --no-rerank` disables reranker.
- `run_answer_generation.py --top-k N`, `--no-rerank`, `--no-table-enrichment`, `--model ...`.
- `run_retrieval.py evaluate --top-k 5` evaluates whether expected circular appears in top 5.

---

## 25. How retrieval quality is measured and tuned

### 25.1 Evaluation script (`src/retrieval/evaluation.py`)

Command:

```powershell
.\venv\Scripts\python.exe run_retrieval.py evaluate --qa evaluation/qa_set.csv --top-k 5
```

It runs every question in the CSV through `RetrievalEngine.retrieve(question, final_k=max(top_k, 10), rerank=...)` and writes:
- `data/processed/checkpoints/reports/retrieval_eval_<timestamp>.md`
- `data/processed/checkpoints/reports/retrieval_eval_<timestamp>.csv`

### 25.2 Metrics in simple words

| Metric | Meaning |
| :--- | :--- |
| `Recall@k` | Fraction of answerable questions whose expected circular appears in top k evidence. Higher is better. |
| `Recall@1` | Same, only top 1. |
| `Recall@10` | Same, top 10 (allows checking if ranking vs candidate recall is the issue). |
| `MRR@10` | Mean Reciprocal Rank: average of 1/rank for the first correct result (rank 1 = 1.0, rank 2 = 0.5, ...). Higher is better. |
| `chunk_hit@k` | Fraction where the exact expected chunk ID appears in top k (when provided). |
| `refusal_rate` | Fraction of unanswerable controls where retrieval says `found=false`. Higher is better (1.0 = always refuses). |
| Latency avg / p95 | Response time in ms. |

### 25.3 Tuning workflow

1. Expand `evaluation/qa_set.csv` to 30–50 questions, including 5–10 unanswerable controls.
2. Record `expected_circular_id` (and `expected_chunk_id` if known) for answerable questions.
3. Run evaluation with reranker on and off; compare.
4. If answerable misses are in ranks 7–12 → try increase `RETRIEVAL_FINAL_K` or reranker pool/score.
5. If unanswerable questions wrongly return `found=true` → raise `RETRIEVAL_MIN_RERANK_SCORE` slightly.
6. If answerable questions are refused → lower gate cautiously or check retrieval keywords/IDs.
7. Re-check latency and token size if raising final_k.
8. Calibrate `RETRIEVAL_MIN_RERANK_SCORE` and `RETRIEVAL_STRONG_RERANK_SCORE` from score distributions; current 0.10/0.50 are provisional.

### 25.4 Current baseline numbers

- Documents: 689 (605 ACTIVE, 84 WITHDRAWN)
- Total chunks: 3,510; active searchable chunks: 2,744
- Embedding: `BAAI/bge-m3`, 1024-d local
- Verification: 15/15 PASS
- Identity audit: 61 ACTIVE/WITHDRAWN pairs, all `same_circular`, 0 anomalies
- Evaluation starter set: 5 rows (3 answerable, 2 unanswerable controls) — expand for meaningful tuning.

---

## 26. Key limitations and practical advice

1. **Each question is retrieved independently.** No multi-turn query rewriting; ask complete questions.
2. **ACTIVE-only by design.** If a user asks about a withdrawn circular, the expected behavior is refusal unless the topic is also covered by an active circular.
3. **Fixed evidence budget (6 chunks).** Good default; tune using evaluation.
4. **Thresholds are provisional (0.10 / 0.50 / 0.30).** Calibrate on a real 30–50 question evaluation set.
5. **Local models are slower on CPU.** First query loads BGE-M3 and reranker (~40–60 s); Ollama model load adds time. Use `qwen2.5:7b` for best JSON/instruction reliability among installed general models.
6. **Chunk size and embedding max length are coupled.** If you increase `CHUNK_MAX_TOKENS` beyond 1024, also increase `EMBED_MAX_SEQ_LENGTH` and re-embed; otherwise vectors silently truncate.
7. **Table enrichment is per-evidence-chunk.** It looks up tables by `<!-- TABLE: ... -->` markers; tables not referenced by retrieved chunks are not automatically included.
8. **Citations are validated, not auto-corrected.** A local model may cite a slightly wrong section; it is marked invalid in the UI so you know to verify. Gemini usually follows exact fields better.
9. **Keyword search uses English stemming.** Very domain-specific abbreviations may still work if they appear in chunks; exact circular IDs/references are better handled through structured lookup.
10. **Vector index vs corpus size.** At ~2.7k active chunks PostgreSQL may choose exact scan; HNSW is present for growth. As corpus grows to tens of thousands, monitor query plans and consider `hnsw.ef_search` tuning.

---

**End of document.** This describes the complete implemented pipeline as of 22 December 2026, including ingestion, preprocessing, chunking, embedding, PostgreSQL/pgvector storage and indexing, hybrid retrieval, RRF fusion, reranking, selection, grounded answer generation, citation validation, and UI persistence.
