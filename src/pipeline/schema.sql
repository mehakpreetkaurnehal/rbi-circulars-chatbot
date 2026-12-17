-- ============================================================================
-- Pipeline (post-extraction) schema for RBI circulars
-- File: src/pipeline/schema.sql
--
-- Applied AFTER src/preprocessing/schema.sql (which creates the pre-vector
-- tables circulars / circular_images / circular_tables / preprocessing_checkpoints).
--
-- The token {EMBED_DIM} is substituted at runtime by src/pipeline/db.py so the
-- vector column always matches the configured embedding dimension.
-- ============================================================================

CREATE EXTENSION IF NOT EXISTS vector;

-- ---------------------------------------------------------------------------
-- Image extraction tracking (boundary numbers + method attempts + status)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS image_extractions (
    extraction_id             TEXT PRIMARY KEY,
    doc_uid                   TEXT NOT NULL REFERENCES circulars(doc_uid) ON DELETE CASCADE,
    circular_id               TEXT,
    image_id                  TEXT,
    image_number              INTEGER NOT NULL,
    image_start_image_number  INTEGER NOT NULL,
    image_end_image_number    INTEGER NOT NULL,
    source_type               TEXT,
    local_path                TEXT,
    image_category            TEXT,
    method_used               TEXT,
    methods_attempted         JSONB,
    status                    TEXT NOT NULL,           -- OK | FAILED | OFFLINE_ONLY
    failure_reason            TEXT,
    extracted_text            TEXT,
    anchor_marker             TEXT,
    created_at                TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_image_extractions_doc ON image_extractions (doc_uid);
CREATE INDEX IF NOT EXISTS idx_image_extractions_status ON image_extractions (status);

-- ---------------------------------------------------------------------------
-- Chunks (text + metadata + pgvector embedding)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS circular_chunks (
    chunk_id          TEXT PRIMARY KEY,
    doc_uid           TEXT NOT NULL REFERENCES circulars(doc_uid) ON DELETE CASCADE,
    circular_id       TEXT,
    lifecycle_status  TEXT NOT NULL,
    year              INTEGER,
    chunk_index       INTEGER NOT NULL,
    section_heading   TEXT,
    chunk_type        TEXT NOT NULL,                   -- prose | table | formula | mixed
    token_count       INTEGER,
    char_count        INTEGER,
    chunk_text        TEXT NOT NULL,
    metadata          JSONB,
    image_numbers     JSONB,                            -- refs to image_start/end
    content_sha256    TEXT NOT NULL,
    embedding         vector({EMBED_DIM}),
    embedding_model   TEXT,
    embedding_dim     INTEGER,
    embedding_revision TEXT,
    embedded_at       TIMESTAMPTZ,
    tsv               tsvector GENERATED ALWAYS AS (to_tsvector('english', chunk_text)) STORED,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (doc_uid, chunk_index)
);
CREATE INDEX IF NOT EXISTS idx_chunks_doc_uid ON circular_chunks (doc_uid);
CREATE INDEX IF NOT EXISTS idx_chunks_circular_id ON circular_chunks (circular_id);
CREATE INDEX IF NOT EXISTS idx_chunks_status ON circular_chunks (lifecycle_status);
CREATE INDEX IF NOT EXISTS idx_chunks_tsv ON circular_chunks USING GIN (tsv);
CREATE INDEX IF NOT EXISTS idx_chunks_embedding_hnsw
    ON circular_chunks USING hnsw (embedding vector_cosine_ops);

-- ---------------------------------------------------------------------------
-- Per-circular pipeline stage tracking (resumable)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS pipeline_stages (
    doc_uid          TEXT PRIMARY KEY REFERENCES circulars(doc_uid) ON DELETE CASCADE,
    stage            TEXT NOT NULL DEFAULT 'PENDING',
    chunk_count      INTEGER NOT NULL DEFAULT 0,
    embedding_count  INTEGER NOT NULL DEFAULT 0,
    images_ok        INTEGER NOT NULL DEFAULT 0,
    images_failed    INTEGER NOT NULL DEFAULT 0,
    error_message    TEXT,
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_pipeline_stages_stage ON pipeline_stages (stage);

-- ---------------------------------------------------------------------------
-- Per-stage execution ledger: status, inputs/outputs, timing, errors.
-- One row per (document, stage, attempt) so every run is auditable.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS pipeline_stage_runs (
    run_id          BIGSERIAL PRIMARY KEY,
    doc_uid         TEXT NOT NULL REFERENCES circulars(doc_uid) ON DELETE CASCADE,
    stage           TEXT NOT NULL,
    status          TEXT NOT NULL,               -- RUNNING | SUCCESS | FAILED | SKIPPED
    started_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at     TIMESTAMPTZ,
    duration_ms     INTEGER,
    input_ref       TEXT,
    output_ref      TEXT,
    records_in      INTEGER,
    records_out     INTEGER,
    error_message   TEXT,
    details         JSONB
);
CREATE INDEX IF NOT EXISTS idx_stage_runs_doc_stage
    ON pipeline_stage_runs (doc_uid, stage, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_stage_runs_status
    ON pipeline_stage_runs (status);
