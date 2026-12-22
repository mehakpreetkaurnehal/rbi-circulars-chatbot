-- ============================================================================
-- Chat UI persistence schema for RBI Circulars Chatbot
-- File: ui/schema.sql
--
-- Applied automatically by the UI server on startup (CREATE TABLE IF NOT EXISTS).
-- It is additive and does not modify any existing pipeline table.
-- ============================================================================

CREATE TABLE IF NOT EXISTS chat_conversations (
    conversation_id TEXT PRIMARY KEY,
    title           TEXT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_provider   TEXT,
    last_model      TEXT,
    metadata        JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS idx_chat_conversations_updated
    ON chat_conversations (updated_at DESC);

CREATE TABLE IF NOT EXISTS chat_messages (
    seq             BIGSERIAL UNIQUE,
    message_id      TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL
                    REFERENCES chat_conversations(conversation_id) ON DELETE CASCADE,
    role            TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content         TEXT NOT NULL,
    provider        TEXT,
    model           TEXT,
    answer_status   TEXT,
    generation_status TEXT,
    citations       JSONB,
    evidence        JSONB,
    retrieval_meta  JSONB,
    generation_meta JSONB,
    error           TEXT,
    latency_ms      INTEGER,
    metadata        JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_chat_messages_conversation
    ON chat_messages (conversation_id, seq);
