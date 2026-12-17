"""
Database connection + schema management.
File: src/pipeline/db.py

Reuses the existing PostgreSQL credentials (src/preprocessing/config.PgConfig)
and applies BOTH the pre-vector schema (src/preprocessing/schema.sql) and the
new pipeline schema (src/pipeline/schema.sql) with the configured vector dim.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Optional

import psycopg2
import psycopg2.extensions

from src.preprocessing.config import PgConfig

from .config import EMBED

log = logging.getLogger("pipeline.db")

_PRE_SCHEMA = Path(__file__).resolve().parents[1] / "preprocessing" / "schema.sql"
_PIPE_SCHEMA = Path(__file__).resolve().parent / "schema.sql"


def connect() -> psycopg2.extensions.connection:
    """Opens a psycopg2 connection using the project's PgConfig."""
    cfg = PgConfig()
    if not cfg.is_configured:
        raise RuntimeError(
            "PostgreSQL not configured. Set PGUSER/PGPASSWORD (or DATABASE_URL) in .env"
        )
    if cfg.database_url:
        return psycopg2.connect(cfg.database_url)
    return psycopg2.connect(
        host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password
    )


def _apply(conn, sql_text: str) -> None:
    with conn.cursor() as cur:
        cur.execute(sql_text)
    conn.commit()


def _current_embedding_dim(conn) -> Optional[int]:
    """Returns the declared dimension of circular_chunks.embedding, if any."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT format_type(a.atttypid, a.atttypmod)
            FROM pg_attribute a
            JOIN pg_class c ON c.oid = a.attrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE c.relname = 'circular_chunks'
              AND a.attname = 'embedding'
              AND NOT a.attisdropped
              AND n.nspname = current_schema()
            """
        )
        row = cur.fetchone()
    if not row or not row[0]:
        return None
    m = re.search(r"vector\((\d+)\)", row[0])
    return int(m.group(1)) if m else None


def _migrate(conn) -> None:
    """Idempotent, non-destructive migrations for evolving installations.

    * adds embedding provenance columns to older tables,
    * converts the embedding column when EMBED_DIM changes (never mixes dims),
    * resets stale embedding counters so chunks are re-embedded.
    """
    with conn.cursor() as cur:
        cur.execute("ALTER TABLE circular_chunks ADD COLUMN IF NOT EXISTS embedding_model TEXT")
        cur.execute("ALTER TABLE circular_chunks ADD COLUMN IF NOT EXISTS embedding_dim INTEGER")
        cur.execute("ALTER TABLE circular_chunks ADD COLUMN IF NOT EXISTS embedding_revision TEXT")
        cur.execute("ALTER TABLE circular_chunks ADD COLUMN IF NOT EXISTS embedded_at TIMESTAMPTZ")
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_chunks_embedding_model "
            "ON circular_chunks (embedding_model)"
        )
    conn.commit()

    current = _current_embedding_dim(conn)
    if current is not None and current != EMBED.dim:
        log.warning(
            "Embedding column is vector(%s) but EMBED_DIM=%d; rebuilding column and index.",
            current,
            EMBED.dim,
        )
        with conn.cursor() as cur:
            cur.execute("DROP INDEX IF EXISTS idx_chunks_embedding_hnsw")
            cur.execute(
                f"ALTER TABLE circular_chunks "
                f"ALTER COLUMN embedding TYPE vector({EMBED.dim}) "
                f"USING NULL::vector({EMBED.dim})"
            )
            cur.execute(
                "UPDATE circular_chunks SET embedding_model=NULL, embedding_dim=NULL, "
                "embedding_revision=NULL, embedded_at=NULL"
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_chunks_embedding_hnsw "
                "ON circular_chunks USING hnsw (embedding vector_cosine_ops)"
            )
            # Stale stage counters must not claim embeddings that no longer exist.
            cur.execute(
                "UPDATE pipeline_stages SET embedding_count=0, "
                "stage=CASE WHEN stage IN ('EMBEDDED','STORED','VERIFIED') "
                "THEN 'CHUNKED' ELSE stage END"
            )
        conn.commit()
        log.info("Migrated embedding column to vector(%d).", EMBED.dim)


def ensure_schema() -> None:
    """Idempotently creates every table/index needed by the pipeline."""
    pre = _PRE_SCHEMA.read_text(encoding="utf-8")
    pipe = _PIPE_SCHEMA.read_text(encoding="utf-8").replace("{EMBED_DIM}", str(EMBED.dim))
    conn = connect()
    try:
        _apply(conn, pre)
        _apply(conn, pipe)
        _migrate(conn)
        log.info("Pipeline schema verified (vector dim=%d).", EMBED.dim)
    finally:
        conn.close()


def scalar(conn, sql: str, params=None):
    with conn.cursor() as cur:
        cur.execute(sql, params or ())
        row = cur.fetchone()
        return row[0] if row else None


def fetch_all(conn, sql: str, params=None):
    with conn.cursor() as cur:
        cur.execute(sql, params or ())
        return cur.fetchall()


def vector_literal(vec) -> str:
    """Formats a float list as a pgvector literal: '[0.1,0.2,...]'."""
    return "[" + ",".join(f"{float(x):.7g}" for x in vec) + "]"
