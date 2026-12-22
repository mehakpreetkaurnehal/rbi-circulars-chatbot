# Retrieval Guide (Phase D — search layer)

This guide explains the retrieval layer that sits on top of the stored
knowledge base (689 circulars, 3,510 embedded chunks). It answers one
question: **"Which ACTIVE RBI circular chunks are the best evidence for this
question, and what are their citations?"**

It does **not** generate answers, and it uses **no API keys**.

- Rules and thresholds: [`docs/RETRIEVAL_RULES.md`](RETRIEVAL_RULES.md)
- Storage pipeline: [`SETUP_GUIDE.md`](../SETUP_GUIDE.md)

---

## 1. What is guaranteed

| Guarantee | How |
| :--- | :--- |
| Only **ACTIVE** circulars are returned | SQL filter on both `circulars.lifecycle_status` and `circular_chunks.lifecycle_status`; WITHDRAWN never reaches evidence |
| No data is modified | Retrieval only runs `SELECT` statements |
| No API keys / no network at query time | Local BGE-M3 for the question + local cross-encoder reranker from the HF cache |
| Vectors cannot be mixed | Engine refuses to start if stored `embedding_model`, `embedding_dim` or `embedding_revision` differ from the query embedder |
| Every evidence item is traceable | `chunk_id`, `circular_id`, reference number, title, year, issue date, section heading, scores, identity verdict |
| Duplicate circular IDs never double-cite | ACTIVE-only scope + max 2 chunks per circular_id |
| Explicit IDs/references always resolve | Structured lookup is deterministic, leads the evidence list, and is exempt from the rerank gate |

---

## 2. Architecture

```mermaid
flowchart TD
    Q["User question"] --> K["extract_query_keys<br/>quoted circular id / RBI ref"]
    Q --> E["BGE-M3 local embedder<br/>(same model/revision as corpus)"]
    K --> S["Structured lookup<br/>ACTIVE catalogue"]
    E --> V["Vector search (pgvector cosine)<br/>top 50, ACTIVE only"]
    Q --> F["Full-text search (PostgreSQL tsv)<br/>distinctive lexemes, IDF-weighted, top 50"]
    V --> R["RRF fusion<br/>k=60 + structured boost"]
    F --> R
    S --> R
    R --> RR["Local cross-encoder rerank<br/>top 12 (max 3/circular) -> 0..1"]
    RR --> SEL["Selection + gates<br/>max 2/circular, no adjacent, min score"]
    SEL --> ID["Identity validation<br/>ACTIVE vs WITHDRAWN twin"]
    ID --> OUT["Evidence JSON<br/>+ citations"]
```

### Files

| File | Purpose |
| :--- | :--- |
| `src/retrieval/config.py` | All retrieval settings (env-overridable), hard-coded ACTIVE scope |
| `src/retrieval/identity.py` | Reference normalisation, ACTIVE/WITHDRAWN pair classification, read-only audit |
| `src/retrieval/search.py` | Vector search, IDF-weighted full-text search, structured id/reference lookup |
| `src/retrieval/reranker.py` | Local cross-encoder; normalises scores to 0..1 with sigmoid |
| `src/retrieval/pipeline.py` | `RetrievalEngine`: fusion, selection, identity, evidence, `format_context` |
| `src/retrieval/evaluation.py` | Recall@k, MRR, refusal-rate harness over `evaluation/qa_set.csv` |
| `run_retrieval.py` | CLI: `ask`, `audit-identity`, `evaluate` |
| `evaluation/qa_set.csv` | Evaluation question set (5 starter/control rows — expand to 30–50) |

---

## 3. Query flow, step by step

1. **Extract structured keys.**
   - Patterns like `circular 12836`, `circular_id=12836`, `Id=12836` are treated as a circular id.
   - `RBI/2024-2025/101` and `Ref.No....` are treated as reference numbers.
2. **Embed the question** with local `BAAI/bge-m3` (same revision stored with every chunk).
3. **Candidate generation (three independent branches):**
   - **Vector:** cosine similarity `1 - (embedding <=> query_vector)` over ACTIVE chunks; top 50.
     At the current 2,744-chunk size PostgreSQL plans this as an exact scan + top-N sort
     (~60–100 ms), which also guarantees the top 50 are ACTIVE. The HNSW index stays in
     place for corpus growth (see §8 for the benchmark).
   - **Full-text:** converts the question to English lexemes, keeps the *distinctive* ones
     (document frequency ≤ 15% of ACTIVE chunks; if none qualify, all lexemes), searches
     `tsv` through the GIN index with an OR query, and scores matches by **IDF-weighted
     coverage** of those terms. This stops boilerplate like "scheduled commercial banks"
     from drowning a rare key term like "LCR".
   - **Structured:** exact match on ACTIVE `circular_id`, short `rbi_circular_no`, or
     normalised `circular_number`. Injects the matched document's first chunks.
4. **RRF fusion.** Each list contributes `1 / (60 + rank)`; chunks from a structured-matched
   document get an extra boost of the same size. This avoids comparing cosine (0..1),
   keyword coverage and rerank scores directly.
5. **Local rerank.** Builds a pool of up to 12 fused candidates, at most 3 per circular
   (diversity), structured matches first. Each pool item is scored with the question by a
   local cross-encoder (`BAAI/bge-reranker-base` on CPU) using title + section heading +
   first 1,000 characters of body. Scores are normalised to 0..1 (sigmoid; BGE reranker
   already applies its sigmoid head). Exact structured matches lead the list after sorting.
6. **Selection.**
   - Drop chunks below `RETRIEVAL_MIN_RERANK_SCORE` (default 0.10, provisional); structured
     matches are exempt.
   - At most 2 chunks per `circular_id`; duplicate `content_sha256` dropped; adjacent chunks
     of the same document are not both selected (they share ~140 tokens of overlap).
   - Final set = up to 6 chunks.
7. **Identity validation.** For each selected document, compare its ACTIVE row to any WITHDRAWN
   row with the same `circular_id`:
   - `same_circular`: normalised references match -> verified.
   - anomalies -> `identity.verified=false` and a warning is added.
   - No data is changed.
8. **Output** (`result` dict):
   - `found`, `confidence` (top rerank score), `strength` (strong/moderate/weak)
   - `scope: "ACTIVE"`, `keys`, `warnings`
   - `evidence[]`: `chunk_id`, `doc_uid`, `circular_id`, `circular_number`, `rbi_circular_no`,
     `title`, `year`, `issue_date`, `department`, `section_heading`, `chunk_type`,
     `chunk_index`, `token_count`, `text` (YAML front matter removed),
     `scores {vector, fts, rrf, rerank}`, `identity`
   - `stats`: branch counts, `reranked`, `selected`, `rerank_enabled`, per-stage latency

`format_context(result)` (used with `--context`) renders the evidence as the
exact block the future answer layer should receive.

For an explicit ID/reference question the relevance score can be low (e.g. "What does
circular 12836 say?" -> rerank 0.0001) because the body never repeats its own
`circular_id`; the result is still `found=true` with the matched circular first.

---

## 4. Identity validation (Circular ID vs Reference ID)

- `circular_id` is the canonical identity (RBI page id).
- Reference numbers are compared after normalisation:
  uppercase, strip `RBI/YYYY-YYYY/NNN` / `RBI/YYYY-YY/NNN` prefix, strip `Ref.No.`,
  remove separators/spaces.
- Last audit result (read-only, 20 Dec 2026):
  - 689 documents: 605 ACTIVE, 84 WITHDRAWN
  - 61 ACTIVE/WITHDRAWN pairs share a `circular_id`; **all 61 classify as `same_circular`**
  - 0 cross-id reference matches, 0 chunk/document status mismatches
  - 1 document has no `circular_id` (`withdrawn_supervision_1`, WITHDRAWN — not searchable)
- Run the audit yourself:
  ```powershell
  .\venv\Scripts\python.exe run_retrieval.py audit-identity --save
  ```

Because retrieval is ACTIVE-only, the 61 withdrawn twins are never returned; the
classification is attached for auditability and future cleanup decisions.

---

## 5. Commands

All commands run from `D:\rbi-circulars-chatbot` with Docker running
(`docker start rbi-pgvector`).

```powershell
# 1) Ask a question (human-readable evidence with citations)
.\venv\Scripts\python.exe run_retrieval.py ask "What are the LCR requirements for scheduled commercial banks?"

# 2) Same, JSON output (for the future answer layer / UI)
.\venv\Scripts\python.exe run_retrieval.py ask "What is the liquidity adjustment facility rate?" --json

# 3) Compare without the local reranker
.\venv\Scripts\python.exe run_retrieval.py ask "..." --no-rerank

# 4) Show more text / print the LLM context block
.\venv\Scripts\python.exe run_retrieval.py ask "..." --show-text 1500 --context

# 5) Structured lookup examples (quoted circular id / reference)
.\venv\Scripts\python.exe run_retrieval.py ask "What does circular 12836 say?"
.\venv\Scripts\python.exe run_retrieval.py ask "Summary of RBI/2024-2025/101"

# 6) Identity audit (read-only)
.\venv\Scripts\python.exe run_retrieval.py audit-identity --save

# 7) Evaluate retrieval on the question set
.\venv\Scripts\python.exe run_retrieval.py evaluate --qa evaluation/qa_set.csv --top-k 5
.\venv\Scripts\python.exe run_retrieval.py evaluate --qa evaluation/qa_set.csv --top-k 5 --no-rerank
```

Shorthand: `run_retrieval.py "question"` is treated as `ask "question"`.

Reports are written to `data/processed/checkpoints/reports/`:
`retrieval_eval_<timestamp>.md` and `.csv`.

---

## 6. Configuration (environment / `.env`, all optional)

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `RETRIEVAL_VECTOR_K` | 50 | Vector candidates |
| `RETRIEVAL_FTS_K` | 50 | Full-text candidates |
| `RETRIEVAL_RRF_K` | 60 | RRF smoothing constant |
| `RETRIEVAL_STRUCTURED_BOOST` | 1.0 | Boost for quoted-id/reference matches |
| `RETRIEVAL_RERANK` | 1 | Enable local reranker |
| `RETRIEVAL_RERANK_MODEL` | `BAAI/bge-reranker-base` | Local CrossEncoder model id |
| `RETRIEVAL_RERANK_CANDIDATES` | 12 | Candidates sent to the reranker |
| `RETRIEVAL_RERANK_MAX_CHARS` | 1000 | Title + heading + body prefix per candidate (CPU speed) |
| `RETRIEVAL_RERANK_LOCAL_ONLY` | 1 | Never use network for the reranker |
| `RETRIEVAL_CANDIDATE_MAX_PER_CIRCULAR` | 3 | Diversity cap before reranking |
| `RETRIEVAL_FINAL_K` | 6 | Evidence chunks returned |
| `RETRIEVAL_MAX_PER_CIRCULAR` | 2 | Final diversity cap |
| `RETRIEVAL_AVOID_ADJACENT` | 1 | Skip adjacent (overlapping) chunks of a doc |
| `RETRIEVAL_MIN_RERANK_SCORE` | 0.10 | Provisional relevance gate (calibrate on eval set) |
| `RETRIEVAL_STRONG_RERANK_SCORE` | 0.50 | "strong" label threshold |
| `RETRIEVAL_MIN_VECTOR_SCORE` | 0.30 | Gate when reranker is disabled |

The search scope is **not configurable**: it is always `ACTIVE`.

---

## 7. Evaluation set (`evaluation/qa_set.csv`)

Header (already created with 3 starter questions + 2 unanswerable controls):

```
qid,question,expected_circular_id,expected_section,expected_chunk_id,category,difficulty,answerable,notes
```

The starter rows are illustrative; **the user authors the real 30–50 questions**
(including 5–10 `answerable=no` controls).

How to add questions:

1. Write a realistic question.
2. Find the source chunk, e.g.:
   ```powershell
   .\venv\Scripts\python.exe run_retrieval.py ask "your question" --show-text 200
   ```
   or query the DB with `tsv @@ websearch_to_tsquery('english', '...')` and read the chunk.
3. Record `expected_circular_id` (and `expected_chunk_id` if known), and `answerable=yes`.
4. Add 5–10 `answerable=no` questions (things not in the current corpus).
5. Run `evaluate` with and without rerank. Compare `recall@5`, `mrr@10`, `refusal_rate`.

Metrics explained:

- `recall@k` — share of answerable questions where the expected circular appears in the top k.
- `mrr@10` — mean reciprocal rank of the first expected circular (higher = better ranking).
- `chunk_hit@k` — stricter, only when `expected_chunk_id` is filled.
- `refusal_rate` — share of unanswerable questions correctly marked `found=false`.

Acceptance target: recall@5 >= 0.90 on answerable questions, 0 answered unanswerable
questions, and no duplicate `circular_id` in evidence.

---

## 8. Verification snapshot (20 Dec 2026)

What was actually run and observed during implementation:

| Check | Result |
| :--- | :--- |
| Identity audit (`audit-identity --save`) | **PASS** — 689 docs, 61 pairs all `same_circular`, 0 cross-id refs, 0 status mismatches |
| ACTIVE-only smoke (6 queries incl. withdrawn-only title + unanswerable controls) | **PASS** — every evidence item was an ACTIVE doc (`active_*`), max 2 per circular, no duplicate chunk, all `identity.verified=true` |
| Structured lookup | `circular 12836` -> `active_12836_chunk_0001` first (`found=true`); `RBI/2024-2025/101` -> `active_12761_chunk_0001` first (rerank 0.9643) |
| Vector plan on 2,744 ACTIVE chunks | PostgreSQL chose Seq Scan + top-N sort: ~58–100 ms per query |
| Forced HNSW (raw, no filter) | ~50 ms, but returned 48 rows of which only 34 were ACTIVE — unsafe without over-fetch; index stays for growth |
| FTS + RRF | ~120–180 ms (FTS hits 47–50, candidates 80–97) |
| Rerank 12 candidates (CPU) | ~7–15 s per query after ~8–15 s model load; `BAAI/bge-reranker-base` preferred over MiniLM-L6 for quality |
| First query in a fresh process | ~40–60 s (BGE-M3 load ~25–30 s + reranker load/score) |
| Warm query in the same process | ~7–9 s (embed ~0.28 s, search ~0.15 s, rerank dominates) |
| Eval harness on starter set (gate 0.05) | rerank off: recall@5 1.0, MRR 0.583, refusal 0.0; rerank on: recall@5 1.0, MRR 0.667, refusal 0.5 |
| Gate calibration | unrelated Sensex question scored 0.0837 and passed 0.05 -> default raised to 0.10 |
| Re-run at gate 0.10 (rerank on) | recall@5 1.0, MRR@10 0.667, refusal_rate **1.0** (both starter controls refused), 0 errors; report `retrieval_eval_20261220_224800.md` (still calibrate on the real QA set) |
| API key usage | none — retrieval code contains no API/network calls; local HF cache only |

Note: each CLI invocation is a new process, so every `run_retrieval.py ask` pays the
cold model-load cost. For many questions (evaluation or a UI backend), reuse one
`RetrievalEngine` instance in-process.

---

## 9. Known limits and next phase

- **Thresholds are provisional.** Recalibrate `RETRIEVAL_MIN_RERANK_SCORE` from the
  evaluation set once 30–50 questions exist; it was only smoke-tested on starter rows.
  With the reranker disabled, the vector-score fallback (0.30) marked both unanswerable
  controls as found, so refusal quality depends on the reranker or a stronger gate.
- **Starter expected answers are guesses.** Q001–Q003 in `qa_set.csv` were illustrative;
  verify/rewrite them when authoring the real question set.
- **No answer generation yet.** The next layer takes `format_context(result)` and an LLM,
  must cite `chunk_id` / `circular_id`, and must refuse when evidence is weak. Decide then:
  local LLM (no key) or an API key.
- **Catalogue duplicates are parked.** Both collections and the withdrawn catalogue remain
  untouched per instruction. Retrieval stays correct through ACTIVE-only scope and
  per-circular caps. Data-level dedup is a later phase.
- **Manual content sign-off is still a parallel gate** before go-live.
- **English FTS.** Full-text branch is English; dense vectors (BGE-M3) are multilingual.
  Hindi/regional queries will rely mostly on the vector branch until a multilingual FTS
  config is added.
- **CPU latency.** Reranking dominates per-question time on CPU; the first call in a
  process also loads both models. Run the engine as a long-lived service to amortise this.
