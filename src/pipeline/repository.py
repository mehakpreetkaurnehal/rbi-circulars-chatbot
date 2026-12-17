"""
Storage / repository layer.
File: src/pipeline/repository.py

All SQL writes/reads for the pipeline live here, separated from business logic.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

import psycopg2
from psycopg2.extras import Json

from .config import STAGE_ORDER
from .db import vector_literal

log = logging.getLogger("pipeline.repo")


# --------------------------------------------------------------------------- #
# Image extractions
# --------------------------------------------------------------------------- #
def replace_image_extractions(conn, doc_uid: str, records: List[Dict[str, Any]]) -> int:
    with conn.cursor() as cur:
        cur.execute("DELETE FROM image_extractions WHERE doc_uid = %s", (doc_uid,))
        for r in records:
            cur.execute(
                """
                INSERT INTO image_extractions (
                    extraction_id, doc_uid, circular_id, image_id, image_number,
                    image_start_image_number, image_end_image_number, source_type,
                    local_path, image_category, method_used, methods_attempted,
                    status, failure_reason, extracted_text, anchor_marker
                ) VALUES (
                    %(extraction_id)s, %(doc_uid)s, %(circular_id)s, %(image_id)s, %(image_number)s,
                    %(image_start_image_number)s, %(image_end_image_number)s, %(source_type)s,
                    %(local_path)s, %(image_category)s, %(method_used)s, %(methods_attempted)s,
                    %(status)s, %(failure_reason)s, %(extracted_text)s, %(anchor_marker)s
                )
                """,
                r,
            )
    conn.commit()
    return len(records)


# --------------------------------------------------------------------------- #
# Chunks
# --------------------------------------------------------------------------- #
def replace_chunks(conn, doc_uid: str, rows: List[Dict[str, Any]]) -> int:
    with conn.cursor() as cur:
        cur.execute("DELETE FROM circular_chunks WHERE doc_uid = %s", (doc_uid,))
        for r in rows:
            cur.execute(
                """
                INSERT INTO circular_chunks (
                    chunk_id, doc_uid, circular_id, lifecycle_status, year,
                    chunk_index, section_heading, chunk_type, token_count, char_count,
                    chunk_text, metadata, image_numbers, content_sha256
                ) VALUES (
                    %(chunk_id)s, %(doc_uid)s, %(circular_id)s, %(lifecycle_status)s, %(year)s,
                    %(chunk_index)s, %(section_heading)s, %(chunk_type)s, %(token_count)s, %(char_count)s,
                    %(chunk_text)s, %(metadata)s, %(image_numbers)s, %(content_sha256)s
                )
                """,
                r,
            )
    conn.commit()
    return len(rows)


def chunks_for_doc(conn, doc_uid: str) -> List[tuple]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT chunk_id, content_sha256, chunk_text FROM circular_chunks WHERE doc_uid = %s ORDER BY chunk_index",
            (doc_uid,),
        )
        return cur.fetchall()


def set_embeddings(
    conn, updates: List[tuple], meta: Optional[Dict[str, Any]] = None
) -> int:
    """updates: list of (vector_literal_str, chunk_id); meta: model provenance."""
    meta = meta or {}
    model = meta.get("embedding_model")
    dim = meta.get("embedding_dim")
    revision = meta.get("embedding_revision")
    n = 0
    with conn.cursor() as cur:
        for vec_lit, chunk_id in updates:
            cur.execute(
                """
                UPDATE circular_chunks
                SET embedding = %s::vector,
                    embedding_model = %s,
                    embedding_dim = %s,
                    embedding_revision = %s,
                    embedded_at = NOW()
                WHERE chunk_id = %s
                """,
                (vec_lit, model, dim, revision, chunk_id),
            )
            n += 1
    conn.commit()
    return n


def count_embeddings(conn, doc_uid: str) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FROM circular_chunks WHERE doc_uid = %s AND embedding IS NOT NULL",
            (doc_uid,),
        )
        return int(cur.fetchone()[0])


# --------------------------------------------------------------------------- #
# Stage tracking
# --------------------------------------------------------------------------- #
def set_stage(
    conn,
    doc_uid: str,
    stage: str,
    *,
    chunk_count: Optional[int] = None,
    embedding_count: Optional[int] = None,
    images_ok: Optional[int] = None,
    images_failed: Optional[int] = None,
    error_message: Optional[str] = None,
) -> None:
    with conn.cursor() as cur:
        # Keep the recorded stage monotonic so re-entering an earlier stage on
        # resume never hides later completed work.
        cur.execute("SELECT stage FROM pipeline_stages WHERE doc_uid = %s", (doc_uid,))
        row = cur.fetchone()
        current = row[0] if row else "PENDING"
        if STAGE_ORDER.get(stage, 0) < STAGE_ORDER.get(current, 0):
            stage = current
        cur.execute(
            """
            INSERT INTO pipeline_stages (doc_uid, stage, chunk_count, embedding_count,
                                         images_ok, images_failed, error_message, updated_at)
            VALUES (%s, %s, COALESCE(%s,0), COALESCE(%s,0), COALESCE(%s,0), COALESCE(%s,0), %s, NOW())
            ON CONFLICT (doc_uid) DO UPDATE SET
                stage = EXCLUDED.stage,
                chunk_count = COALESCE(%s, pipeline_stages.chunk_count),
                embedding_count = COALESCE(%s, pipeline_stages.embedding_count),
                images_ok = COALESCE(%s, pipeline_stages.images_ok),
                images_failed = COALESCE(%s, pipeline_stages.images_failed),
                error_message = EXCLUDED.error_message,
                updated_at = NOW()
            """,
            (doc_uid, stage, chunk_count, embedding_count, images_ok, images_failed, error_message,
             chunk_count, embedding_count, images_ok, images_failed),
        )
    conn.commit()


# --------------------------------------------------------------------------- #
# Per-stage execution ledger
# --------------------------------------------------------------------------- #
def start_stage_run(
    conn,
    doc_uid: str,
    stage: str,
    *,
    input_ref: Optional[str] = None,
    records_in: Optional[int] = None,
    details: Optional[Dict[str, Any]] = None,
) -> int:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO pipeline_stage_runs
                (doc_uid, stage, status, input_ref, records_in, details)
            VALUES (%s, %s, 'RUNNING', %s, %s, %s)
            RETURNING run_id
            """,
            (doc_uid, stage, input_ref, records_in, Json(details) if details else None),
        )
        run_id = int(cur.fetchone()[0])
    conn.commit()
    return run_id


def finish_stage_run(
    conn,
    run_id: int,
    status: str,
    *,
    output_ref: Optional[str] = None,
    records_out: Optional[int] = None,
    error_message: Optional[str] = None,
    details: Optional[Dict[str, Any]] = None,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE pipeline_stage_runs
            SET status = %s,
                finished_at = NOW(),
                duration_ms = CAST(EXTRACT(EPOCH FROM (NOW() - started_at)) * 1000 AS INTEGER),
                output_ref = COALESCE(%s, output_ref),
                records_out = COALESCE(%s, records_out),
                error_message = %s,
                details = COALESCE(%s, details)
            WHERE run_id = %s
            """,
            (status, output_ref, records_out, error_message,
             Json(details) if details else None, run_id),
        )
    conn.commit()


def close_stale_stage_runs(conn, reason: str = "interrupted before completion") -> int:
    """Marks RUNNING rows left by a crashed/stopped process as ABANDONED."""
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE pipeline_stage_runs
            SET status = 'ABANDONED',
                finished_at = NOW(),
                duration_ms = CAST(EXTRACT(EPOCH FROM (NOW() - started_at)) * 1000 AS INTEGER),
                error_message = COALESCE(error_message, %s)
            WHERE status = 'RUNNING'
            """,
            (reason,),
        )
        n = cur.rowcount
    conn.commit()
    return int(n)


def get_stage(conn, doc_uid: str) -> Optional[str]:
    with conn.cursor() as cur:
        cur.execute("SELECT stage FROM pipeline_stages WHERE doc_uid = %s", (doc_uid,))
        row = cur.fetchone()
        return row[0] if row else None


def count(conn, table: str, where: str = "", params=None) -> int:
    sql = f"SELECT COUNT(*) FROM {table}" + (f" WHERE {where}" if where else "")
    with conn.cursor() as cur:
        cur.execute(sql, params or ())
        return int(cur.fetchone()[0])