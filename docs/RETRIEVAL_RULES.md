# Retrieval Rules (v1)

Agreed rules for the RBI circular retrieval layer. Implementation lives in
`src/retrieval/` and is invoked through `run_retrieval.py`.

## Scope

- Searchable scope is **ACTIVE circulars only** (605 documents / 2,744 chunks at the last baseline).
- **WITHDRAWN circulars are never returned**, never sent to the answer layer, and never cited.
- Both collections stay in the database unchanged. No duplicate rows are deleted from
  either collection in this phase.
- If the user quotes a reference that only exists in the WITHDRAWN set, retrieval
  returns no structured hit and records `quoted_reference_not_found`.

## Identity validation (Circular ID vs Reference ID)

- Canonical identity: `circulars.circular_id` (RBI website page id).
- Content reference: `circulars.circular_number` (full department reference) and
  `rbi_circular_no` (short `RBI/YYYY-YYYY/NNN` when present).
- Normalisation: uppercase, strip the `RBI/YYYY-YYYY/NNN` or `RBI/YYYY-YY/NNN`
  grade prefix and `Ref.No.`, remove separators.
- Pair classification (ACTIVE row vs WITHDRAWN twin sharing `circular_id`):
  - `same_circular` - reference numbers match after normalisation.
  - `same_circular_unverified` - no usable reference on one side.
  - `same_id_reference_mismatch` - same page id, different reference -> review flag.
  - `duplicate_reference_different_id` - same reference under different page ids -> review flag.
- Read-only audit: `python run_retrieval.py audit-identity` (also `--save` to write a report).
- At retrieval time the validation verdict is attached to every evidence item
  (`identity.verified`). Anomalies are logged in `warnings`; data is not modified.
- Last audit: 61 ACTIVE/WITHDRAWN pairs, all classified `same_circular`, 0 anomalies,
  0 chunk/document status mismatches.

## Candidate generation (all branches ACTIVE-only)

| Branch | Method | Default |
| :--- | :--- | ---: |
| Semantic | Cosine similarity using local `BAAI/bge-m3` (same revision as corpus); joins `circulars` and filters both statuses | top 50 |
| Keyword | PostgreSQL full-text on generated `tsv` (GIN); distinctive question lexemes (document frequency <= 15% of ACTIVE chunks, else all lexemes) combined with OR; ranked by IDF-weighted coverage | top 50 |
| Structured | quoted `circular_id` / RBI reference matched against ACTIVE catalogue | deterministic |

- Exact scan versus HNSW: at the current 2,744-chunk size PostgreSQL chooses an exact
  scan with top-N sort (~60-100 ms); the HNSW index remains in place for growth and
  must not be used with a hard post-filter that could starve ACTIVE results.
- Fusion: Reciprocal Rank Fusion (RRF, k=60). Structured matches receive a top-rank boost.
- Never mix vectors from a different model, dimension or revision; the engine refuses to start
  if stored provenance does not match the query embedder.
- No API keys are used: embeddings and reranking are local models.

## Reranking

- Local cross-encoder (`BAAI/bge-reranker-base`, CPU, 0..1 relevance score).
- Input pool: up to 12 fused candidates, max 3 per circular for diversity; each pair is
  title + section heading + the first 1,000 chars of the body.
- Exact quoted `circular_id` / reference matches enter the pool first, are placed at the
  top of the evidence list, and are exempt from the rerank relevance gate (the body of a
  circular rarely repeats its own `circular_id`, so a cross-encoder can score a correct
  explicit match near zero).
- Can be disabled with `--no-rerank` or `RETRIEVAL_RERANK=0` for A/B comparison.

## Evidence selection

- At most 1 result per `circular_id` for the first slot; max 2 chunks per circular overall.
- Duplicate `content_sha256` chunks are dropped.
- Adjacent chunks of the same document are not both selected (they overlap by ~140 tokens).
- Final evidence: top 6 chunks by default.
- Chunks below the relevance gate are dropped from evidence (structured matches exempt).

## Answer policy (applies when the answer layer is added)

- Answer only from the returned evidence chunks; no outside knowledge.
- Cite `circular_id`, reference number, title, section heading and `chunk_id`.
- Withdrawn circulars are never cited as current rules.
- Refuse / say "Not found in the available current RBI circulars" when evidence is weak or absent.

## Provisional thresholds (calibrate on `evaluation/qa_set.csv`)

| Setting | Default | Meaning |
| :--- | ---: | :--- |
| `RETRIEVAL_MIN_RERANK_SCORE` | 0.10 | minimum top rerank score for `found=true` (structured matches exempt) |
| `RETRIEVAL_STRONG_RERANK_SCORE` | 0.50 | "strong" confidence label |
| `RETRIEVAL_MIN_VECTOR_SCORE` | 0.30 | fallback gate when reranker is disabled |
| final chunks | 6 | default `RETRIEVAL_FINAL_K` |
| max per circular | 2 | default `RETRIEVAL_MAX_PER_CIRCULAR` |

The 0.10 gate was raised from 0.05 after a smoke test: an unrelated market question
scored 0.0837 and was wrongly marked `found=true` at 0.05. A re-run on the starter
controls at 0.10 refused both (`refusal_rate 1.0`, `recall@5 1.0`). These values are
still provisional until the evaluation question set is authored and scored.

## Acceptance thresholds (evaluation)

- Correct source circular in top 5 for >= 90% of answerable questions.
- MRR reported; 100% of answers (later) cite a real retrieved chunk.
- 0 answered questions from the unanswerable set (or explicit refusal).
- 0 duplicate `circular_id` in returned results.

## Out of scope for v1

- UI, auth, multi-turn memory.
- Answer generation (separate phase; needs an LLM choice - local or API key).
- Deleting/deduplicating catalogue rows (parked; handled at query time by scope + max-per-circular).
- Full withdrawn archive (10,800 entries not ingested).
