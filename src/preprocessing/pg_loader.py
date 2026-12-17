"""
========================================================================================
POSTGRESQL PERSISTENCE LOADER (IDEMPOTENT TRANSACTIONAL UPSERTS)
File: src/preprocessing/pg_loader.py
========================================================================================
PURPOSE:
Applies src/preprocessing/schema.sql and loads preprocessed circular JSON packets into
PostgreSQL tables (circulars, circular_images, circular_tables, preprocessing_checkpoints).
Completely decoupled from HTML/PDF extraction so database schemas or targets can evolve
independently without re-parsing source circulars.
"""

import json
import logging
from pathlib import Path
from typing import Any, Dict, List

import psycopg2
from psycopg2 import sql
from psycopg2.extras import Json

from .config import PgConfig

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"


def _connect(cfg: PgConfig, dbname_override: str = "") -> psycopg2.extensions.connection:
    if cfg.database_url and not dbname_override:
        return psycopg2.connect(cfg.database_url)
    return psycopg2.connect(
        host=cfg.host,
        port=cfg.port,
        dbname=dbname_override or cfg.database,
        user=cfg.user,
        password=cfg.password,
    )


def ensure_database_and_schema(cfg: PgConfig, logger: logging.Logger) -> None:
    """Ensures target PostgreSQL database exists and executes schema.sql."""
    if not cfg.database_url:
        try:
            conn_maint = _connect(cfg, dbname_override="postgres")
            conn_maint.autocommit = True
            with conn_maint.cursor() as cur:
                cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (cfg.database,))
                if not cur.fetchone():
                    cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(cfg.database)))
                    logger.info("Created PostgreSQL database: %s", cfg.database)
            conn_maint.close()
        except psycopg2.Error as exc:
            logger.warning("Maintenance DB check skipped (%s); connecting directly to target DB.", exc)

    conn = _connect(cfg)
    try:
        schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
        with conn.cursor() as cur:
            cur.execute(schema_sql)
        conn.commit()
        logger.info("Verified PostgreSQL schema in database '%s'.", cfg.database)
    finally:
        conn.close()


def upsert_document(
    conn: psycopg2.extensions.connection,
    doc: Dict[str, Any],
    duration_seconds: float = 0.0,
) -> None:
    """Atomically upserts one circular along with its mapped images, tables, and checkpoint."""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO circulars (
                doc_uid, circular_id, lifecycle_status, sub_category, year,
                issue_date, circular_number, rbi_circular_no, title, department,
                addressed_to, source_url, pdf_url, format_classification, source_strategy,
                has_withdrawn_watermark, withdrawn_watermark_url, pdf_page_count,
                has_images, image_count, has_tables, has_complex_tables, table_count,
                clean_markdown, plain_text, markdown_path, json_path, content_sha256, processed_at
            ) VALUES (
                %(doc_uid)s, %(circular_id)s, %(lifecycle_status)s, %(sub_category)s, %(year)s,
                %(issue_date)s, %(circular_number)s, %(rbi_circular_no)s, %(title)s, %(department)s,
                %(addressed_to)s, %(source_url)s, %(pdf_url)s, %(format_classification)s, %(source_strategy)s,
                %(has_withdrawn_watermark)s, %(withdrawn_watermark_url)s, %(pdf_page_count)s,
                %(has_images)s, %(image_count)s, %(has_tables)s, %(has_complex_tables)s, %(table_count)s,
                %(clean_markdown)s, %(plain_text)s, %(markdown_path)s, %(json_path)s, %(content_sha256)s, NOW()
            )
            ON CONFLICT (doc_uid) DO UPDATE SET
                circular_id = EXCLUDED.circular_id,
                lifecycle_status = EXCLUDED.lifecycle_status,
                sub_category = EXCLUDED.sub_category,
                year = EXCLUDED.year,
                issue_date = EXCLUDED.issue_date,
                circular_number = EXCLUDED.circular_number,
                rbi_circular_no = EXCLUDED.rbi_circular_no,
                title = EXCLUDED.title,
                department = EXCLUDED.department,
                addressed_to = EXCLUDED.addressed_to,
                source_url = EXCLUDED.source_url,
                pdf_url = EXCLUDED.pdf_url,
                format_classification = EXCLUDED.format_classification,
                source_strategy = EXCLUDED.source_strategy,
                has_withdrawn_watermark = EXCLUDED.has_withdrawn_watermark,
                withdrawn_watermark_url = EXCLUDED.withdrawn_watermark_url,
                pdf_page_count = EXCLUDED.pdf_page_count,
                has_images = EXCLUDED.has_images,
                image_count = EXCLUDED.image_count,
                has_tables = EXCLUDED.has_tables,
                has_complex_tables = EXCLUDED.has_complex_tables,
                table_count = EXCLUDED.table_count,
                clean_markdown = EXCLUDED.clean_markdown,
                plain_text = EXCLUDED.plain_text,
                markdown_path = EXCLUDED.markdown_path,
                json_path = EXCLUDED.json_path,
                content_sha256 = EXCLUDED.content_sha256,
                processed_at = NOW();
            """,
            doc,
        )

        # Refresh child image and table rows cleanly for idempotency
        cur.execute("DELETE FROM circular_images WHERE doc_uid = %s", (doc["doc_uid"],))
        for img in doc.get("images", []):
            cur.execute(
                """
                INSERT INTO circular_images (
                    image_id, doc_uid, circular_id, sequence_no, source_type,
                    original_src, local_path, width_px, height_px, file_bytes,
                    page_number, anchor_marker, preceding_context, following_context,
                    image_category, agent_status, agent_description
                ) VALUES (
                    %(image_id)s, %(doc_uid)s, %(circular_id)s, %(sequence_no)s, %(source_type)s,
                    %(original_src)s, %(local_path)s, %(width_px)s, %(height_px)s, %(file_bytes)s,
                    %(page_number)s, %(anchor_marker)s, %(preceding_context)s, %(following_context)s,
                    %(image_category)s, %(agent_status)s, %(agent_description)s
                );
                """,
                img,
            )

        cur.execute("DELETE FROM circular_tables WHERE doc_uid = %s", (doc["doc_uid"],))
        for tbl in doc.get("tables", []):
            cur.execute(
                """
                INSERT INTO circular_tables (
                    table_id, doc_uid, circular_id, sequence_no, row_count, col_count,
                    is_complex_merged, extraction_method, anchor_marker,
                    table_markdown, table_html, table_json, agent_status, agent_summary
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                );
                """,
                (
                    tbl["table_id"],
                    tbl["doc_uid"],
                    tbl["circular_id"],
                    tbl["sequence_no"],
                    tbl["row_count"],
                    tbl["col_count"],
                    tbl["is_complex_merged"],
                    tbl["extraction_method"],
                    tbl["anchor_marker"],
                    tbl["table_markdown"],
                    tbl["table_html"],
                    Json(tbl["table_json"]),
                    tbl["agent_status"],
                    tbl["agent_summary"],
                ),
            )

        cur.execute(
            """
            INSERT INTO preprocessing_checkpoints (doc_uid, status, content_sha256, duration_seconds, updated_at)
            VALUES (%s, 'DB_SAVED', %s, %s, NOW())
            ON CONFLICT (doc_uid) DO UPDATE SET
                status = 'DB_SAVED',
                content_sha256 = EXCLUDED.content_sha256,
                duration_seconds = EXCLUDED.duration_seconds,
                error_message = NULL,
                updated_at = NOW();
            """,
            (doc["doc_uid"], doc["content_sha256"], duration_seconds),
        )
    conn.commit()


def load_json_packets_to_pg(json_paths: List[Path], cfg: PgConfig, logger: logging.Logger) -> Dict[str, Any]:
    """Loads a batch of processed JSON packets into PostgreSQL."""
    if not cfg.is_configured:
        logger.warning(
            "PostgreSQL credentials not configured (.env missing PGUSER/PGPASSWORD or DATABASE_URL). "
            "Skipping live PostgreSQL insert; JSON packets remain staged in data/processed/json/."
        )
        return {"loaded": 0, "skipped_no_config": len(json_paths)}

    ensure_database_and_schema(cfg, logger)
    conn = _connect(cfg)
    loaded_uids: List[str] = []
    try:
        for jp in json_paths:
            doc = json.loads(jp.read_text(encoding="utf-8"))
            upsert_document(conn, doc)
            loaded_uids.append(doc["doc_uid"])
            logger.info(
                "PostgreSQL DB_SAVED: %s (images=%d, tables=%d)",
                doc["doc_uid"],
                doc["image_count"],
                doc["table_count"],
            )
    finally:
        conn.close()

    return {"loaded": len(loaded_uids), "loaded_uids": loaded_uids}
