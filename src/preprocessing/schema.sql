-- ============================================================================
-- PostgreSQL Schema for Preprocessed RBI Circulars (Pre-pgvector Stage)
-- File: src/preprocessing/schema.sql
-- ============================================================================

CREATE TABLE IF NOT EXISTS circulars (
    doc_uid                 TEXT PRIMARY KEY,
    circular_id             TEXT,
    lifecycle_status        TEXT NOT NULL CHECK (lifecycle_status IN ('ACTIVE', 'WITHDRAWN')),
    sub_category            TEXT,
    year                    INTEGER NOT NULL,
    issue_date              TEXT,
    circular_number         TEXT,
    rbi_circular_no         TEXT,
    title                   TEXT NOT NULL,
    department              TEXT,
    addressed_to            TEXT,
    source_url              TEXT,
    pdf_url                 TEXT,
    format_classification   TEXT NOT NULL,
    source_strategy         TEXT NOT NULL,
    has_withdrawn_watermark BOOLEAN NOT NULL DEFAULT FALSE,
    withdrawn_watermark_url TEXT,
    pdf_page_count          INTEGER,
    has_images              BOOLEAN NOT NULL DEFAULT FALSE,
    image_count             INTEGER NOT NULL DEFAULT 0,
    has_tables              BOOLEAN NOT NULL DEFAULT FALSE,
    has_complex_tables      BOOLEAN NOT NULL DEFAULT FALSE,
    table_count             INTEGER NOT NULL DEFAULT 0,
    clean_markdown          TEXT NOT NULL,
    plain_text              TEXT,
    markdown_path           TEXT,
    json_path               TEXT,
    content_sha256          TEXT NOT NULL,
    processed_at            TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_circulars_lifecycle ON circulars (lifecycle_status);
CREATE INDEX IF NOT EXISTS idx_circulars_year ON circulars (year);
CREATE INDEX IF NOT EXISTS idx_circulars_circular_id ON circulars (circular_id);

CREATE TABLE IF NOT EXISTS circular_images (
    image_id          TEXT PRIMARY KEY,
    doc_uid           TEXT NOT NULL REFERENCES circulars(doc_uid) ON DELETE CASCADE,
    circular_id       TEXT,
    sequence_no       INTEGER NOT NULL,
    source_type       TEXT NOT NULL,
    original_src      TEXT,
    local_path        TEXT NOT NULL,
    width_px          INTEGER,
    height_px         INTEGER,
    file_bytes        INTEGER,
    page_number       INTEGER,
    anchor_marker     TEXT NOT NULL,
    preceding_context TEXT,
    following_context TEXT,
    image_category    TEXT,
    agent_status      TEXT,
    agent_description TEXT
);

CREATE INDEX IF NOT EXISTS idx_circular_images_doc ON circular_images (doc_uid);

CREATE TABLE IF NOT EXISTS circular_tables (
    table_id          TEXT PRIMARY KEY,
    doc_uid           TEXT NOT NULL REFERENCES circulars(doc_uid) ON DELETE CASCADE,
    circular_id       TEXT,
    sequence_no       INTEGER NOT NULL,
    row_count         INTEGER NOT NULL,
    col_count         INTEGER NOT NULL,
    is_complex_merged BOOLEAN NOT NULL DEFAULT FALSE,
    extraction_method TEXT NOT NULL,
    anchor_marker     TEXT NOT NULL,
    table_markdown    TEXT NOT NULL,
    table_html        TEXT,
    table_json        JSONB,
    agent_status      TEXT,
    agent_summary     TEXT
);

CREATE INDEX IF NOT EXISTS idx_circular_tables_doc ON circular_tables (doc_uid);

CREATE TABLE IF NOT EXISTS preprocessing_checkpoints (
    doc_uid          TEXT PRIMARY KEY REFERENCES circulars(doc_uid) ON DELETE CASCADE,
    status           TEXT NOT NULL,
    content_sha256   TEXT,
    duration_seconds REAL,
    error_message    TEXT,
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Dedicated query views separating Active vs Withdrawn cleanly
CREATE OR REPLACE VIEW active_notifications_preprocessed AS
SELECT * FROM circulars WHERE lifecycle_status = 'ACTIVE';

CREATE OR REPLACE VIEW withdrawn_circulars_preprocessed AS
SELECT * FROM circulars WHERE lifecycle_status = 'WITHDRAWN';
