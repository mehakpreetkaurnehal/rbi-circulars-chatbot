"""
Chat persistence layer for the UI.
File: ui/store.py

Stores conversations and messages in new additive PostgreSQL tables
(``chat_conversations`` and ``chat_messages``). Also imports previously
generated answer JSONL files so they are visible in the UI and saved in the
database.

No existing table is modified.
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from psycopg2.extras import Json, RealDictCursor

from src.pipeline import db

from .config import ANSWER_GENERATION_DIR, UI_SCHEMA_PATH

log = logging.getLogger("ui.store")

_SCHEMA_READY = False
_SCHEMA_LOCK = threading.Lock()


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _new_id() -> str:
    return uuid.uuid4().hex


def ensure_ui_schema(force: bool = False) -> None:
    """Creates chat tables if they do not exist (idempotent)."""
    global _SCHEMA_READY
    if _SCHEMA_READY and not force:
        return
    with _SCHEMA_LOCK:
        if _SCHEMA_READY and not force:
            return
        sql = UI_SCHEMA_PATH.read_text(encoding="utf-8")
        conn = db.connect()
        try:
            with conn.cursor() as cur:
                cur.execute(sql)
            conn.commit()
            _SCHEMA_READY = True
        finally:
            conn.close()


@contextmanager
def _connection():
    ensure_ui_schema()
    conn = db.connect()
    try:
        yield conn
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


def _row_to_dict(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if row is None:
        return None
    return dict(row)


def _jsonable(value: Any) -> Any:
    """Converts datetimes/decimals inside metadata to JSON-safe values."""
    if isinstance(value, (datetime,)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


# --------------------------------------------------------------------------- #
# Conversations and messages
# --------------------------------------------------------------------------- #
def create_conversation(
    *,
    title: str,
    provider: Optional[str] = None,
    model: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    created_at: Optional[str] = None,
) -> Dict[str, Any]:
    conversation_id = _new_id()
    ts = created_at or _utc_now().isoformat()
    clean_title = (title or "New chat").strip()[:120] or "New chat"
    with _connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                INSERT INTO chat_conversations
                    (conversation_id, title, created_at, updated_at,
                     last_provider, last_model, metadata)
                VALUES (%s, %s, COALESCE(%s::timestamptz, NOW()),
                        COALESCE(%s::timestamptz, NOW()), %s, %s, %s)
                RETURNING *
                """,
                (
                    conversation_id,
                    clean_title,
                    ts,
                    ts,
                    provider,
                    model,
                    Json(metadata or {}),
                ),
            )
            row = cur.fetchone()
        conn.commit()
    return _row_to_dict(row)


def get_conversation(conversation_id: str) -> Optional[Dict[str, Any]]:
    with _connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM chat_conversations WHERE conversation_id = %s",
                (conversation_id,),
            )
            return _row_to_dict(cur.fetchone())


def list_conversations(limit: int = 100) -> List[Dict[str, Any]]:
    limit = max(1, min(500, int(limit or 100)))
    with _connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT c.conversation_id,
                       c.title,
                       c.created_at,
                       c.updated_at,
                       c.last_provider,
                       c.last_model,
                       c.metadata,
                       COUNT(m.message_id) AS message_count,
                       (
                           SELECT m2.content
                           FROM chat_messages m2
                           WHERE m2.conversation_id = c.conversation_id
                             AND m2.role = 'assistant'
                           ORDER BY m2.seq DESC
                           LIMIT 1
                       ) AS preview
                FROM chat_conversations c
                LEFT JOIN chat_messages m
                       ON m.conversation_id = c.conversation_id
                GROUP BY c.conversation_id
                ORDER BY c.updated_at DESC, c.created_at DESC
                LIMIT %s
                """,
                (limit,),
            )
            rows = cur.fetchall()
    return [_row_to_dict(r) for r in rows]


def get_messages(conversation_id: str) -> List[Dict[str, Any]]:
    with _connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT message_id, conversation_id, role, content,
                       provider, model, answer_status, generation_status,
                       citations, evidence, retrieval_meta, generation_meta,
                       error, latency_ms, metadata, created_at
                FROM chat_messages
                WHERE conversation_id = %s
                ORDER BY seq ASC
                """,
                (conversation_id,),
            )
            rows = cur.fetchall()
    return [_row_to_dict(r) for r in rows]


def delete_conversation(conversation_id: str) -> bool:
    with _connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM chat_conversations WHERE conversation_id = %s",
                (conversation_id,),
            )
            deleted = cur.rowcount
        conn.commit()
    return bool(deleted)


def save_exchange(
    *,
    conversation_id: Optional[str],
    question: str,
    provider: str,
    model: str,
    answer_payload: Dict[str, Any],
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Atomically saves one user question + one assistant message.

    Creates a conversation if ``conversation_id`` is missing/deleted. Returns
    ``(conversation, messages)`` read back from the database.
    """
    question = (question or "").strip()
    if not question:
        raise ValueError("Question is empty.")

    now = _utc_now()
    user_message_id = _new_id()
    assistant_message_id = _new_id()

    answer_text = str(answer_payload.get("answer") or "").strip()
    answer_status = answer_payload.get("answer_status") or "error"
    generation_status = answer_payload.get("generation_status") or "failed"
    if not answer_text:
        answer_text = str(answer_payload.get("error") or "The answer could not be generated.")
    error = answer_payload.get("error")
    latency_ms = answer_payload.get("latency_ms")
    try:
        latency_ms = int(round(float(latency_ms))) if latency_ms is not None else None
    except (TypeError, ValueError):
        latency_ms = None

    with _connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            conversation = None
            if conversation_id:
                cur.execute(
                    "SELECT * FROM chat_conversations WHERE conversation_id = %s",
                    (conversation_id,),
                )
                conversation = _row_to_dict(cur.fetchone())

            if conversation is None:
                conversation_id = _new_id()
                title = question[:80]
                cur.execute(
                    """
                    INSERT INTO chat_conversations
                        (conversation_id, title, created_at, updated_at,
                         last_provider, last_model, metadata)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    RETURNING *
                    """,
                    (
                        conversation_id,
                        title,
                        now,
                        now,
                        provider,
                        model,
                        Json({"source": "ui_chat"}),
                    ),
                )
                conversation = _row_to_dict(cur.fetchone())
            else:
                conversation_id = conversation["conversation_id"]

            cur.execute(
                """
                INSERT INTO chat_messages
                    (message_id, conversation_id, role, content, provider, model,
                     answer_status, generation_status, citations, evidence,
                     retrieval_meta, generation_meta, error, latency_ms,
                     metadata, created_at)
                VALUES (%s, %s, 'user', %s, %s, %s, NULL, NULL,
                        NULL, NULL, NULL, NULL, NULL, NULL, %s, %s)
                """,
                (
                    user_message_id,
                    conversation_id,
                    question,
                    provider,
                    model,
                    Json({"source": "ui_chat"}),
                    now,
                ),
            )

            cur.execute(
                """
                INSERT INTO chat_messages
                    (message_id, conversation_id, role, content, provider, model,
                     answer_status, generation_status, citations, evidence,
                     retrieval_meta, generation_meta, error, latency_ms,
                     metadata, created_at)
                VALUES (%s, %s, 'assistant', %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s)
                """,
                (
                    assistant_message_id,
                    conversation_id,
                    answer_text,
                    provider,
                    model,
                    answer_status,
                    generation_status,
                    Json(answer_payload.get("citations") or []),
                    Json(answer_payload.get("evidence") or []),
                    Json(answer_payload.get("retrieval_meta") or {}),
                    Json(answer_payload.get("generation_meta") or {}),
                    error,
                    latency_ms,
                    Json({"source": "ui_chat"}),
                    now,
                ),
            )

            cur.execute(
                """
                UPDATE chat_conversations
                SET updated_at = %s, last_provider = %s, last_model = %s
                WHERE conversation_id = %s
                RETURNING *
                """,
                (now, provider, model, conversation_id),
            )
            conversation = _row_to_dict(cur.fetchone())
        conn.commit()

    messages = get_messages(conversation_id)
    return conversation, messages


# --------------------------------------------------------------------------- #
# Import of existing answer-generation JSONL files
# --------------------------------------------------------------------------- #
def _extract_citation_list(record: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Converts answer-generation validated citation wrappers to flat display items."""
    items = record.get("citations") or []
    out: List[Dict[str, Any]] = []
    if not isinstance(items, list):
        return out
    for item in items:
        if not isinstance(item, dict):
            continue
        if "raw" in item or "resolved" in item:
            raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
            resolved = item.get("resolved") if isinstance(item.get("resolved"), dict) else {}
            valid = bool(item.get("valid", True))
            errors = item.get("errors") or []
            out.append(
                {
                    "valid": valid,
                    "errors": errors,
                    "evidence_number": raw.get("evidence_number")
                    if raw.get("evidence_number") is not None
                    else resolved.get("evidence_number"),
                    "circular_id": raw.get("circular_id") or resolved.get("circular_id"),
                    "reference": raw.get("reference") or resolved.get("reference"),
                    "chunk_id": raw.get("chunk_id") or resolved.get("chunk_id"),
                    "section": raw.get("section") or resolved.get("section"),
                    "quote": raw.get("quote"),
                }
            )
        else:
            out.append(
                {
                    "valid": item.get("valid", True),
                    "errors": item.get("errors") or [],
                    "evidence_number": item.get("evidence_number"),
                    "circular_id": item.get("circular_id"),
                    "reference": item.get("reference"),
                    "chunk_id": item.get("chunk_id"),
                    "section": item.get("section"),
                    "quote": item.get("quote"),
                }
            )
    return out


def _source_key(file_name: str, record: Dict[str, Any]) -> str:
    qid = str(record.get("question_id") or "")
    attempt = record.get("attempt_number") or 1
    return f"jsonl:{file_name}:{qid}:{attempt}"


def import_existing_answers(verbose: bool = True) -> Dict[str, Any]:
    """Imports all ``*_answers.jsonl`` files into chat tables (idempotent).

    For each file, only the latest record per Question_ID is imported. Existing
    conversations are detected by metadata source_key and skipped.
    """
    stats = {
        "files_scanned": 0,
        "records_seen": 0,
        "conversations_imported": 0,
        "conversations_skipped": 0,
        "errors": [],
    }
    ensure_ui_schema()
    if not ANSWER_GENERATION_DIR.is_dir():
        return stats

    jsonl_files = sorted(ANSWER_GENERATION_DIR.glob("*_answers.jsonl"))
    if not jsonl_files:
        return stats

    with _connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            for path in jsonl_files:
                stats["files_scanned"] += 1
                latest_by_qid: Dict[str, Dict[str, Any]] = {}
                try:
                    with path.open("r", encoding="utf-8") as handle:
                        for line in handle:
                            line = line.strip()
                            if not line:
                                continue
                            try:
                                record = json.loads(line)
                            except json.JSONDecodeError:
                                stats["errors"].append(f"{path.name}: invalid JSON line")
                                continue
                            if not isinstance(record, dict):
                                continue
                            stats["records_seen"] += 1
                            qid = str(record.get("question_id") or "")
                            if not qid:
                                continue
                            # Keep latest record by attempt_number (fallback: file order).
                            prev = latest_by_qid.get(qid)
                            if prev is None:
                                latest_by_qid[qid] = record
                            else:
                                prev_attempt = int(prev.get("attempt_number") or 0)
                                cur_attempt = int(record.get("attempt_number") or 0)
                                if cur_attempt >= prev_attempt:
                                    latest_by_qid[qid] = record
                except Exception as exc:  # noqa: BLE001
                    stats["errors"].append(f"{path.name}: {type(exc).__name__}: {exc}")
                    continue

                for qid, record in latest_by_qid.items():
                    source_key = _source_key(path.name, record)
                    cur.execute(
                        """
                        SELECT conversation_id
                        FROM chat_conversations
                        WHERE metadata->>'source_key' = %s
                        LIMIT 1
                        """,
                        (source_key,),
                    )
                    if cur.fetchone():
                        stats["conversations_skipped"] += 1
                        continue

                    question = str(record.get("question") or "").strip()
                    if not question:
                        continue

                    config = record.get("config") or {}
                    generation = record.get("generation") or {}
                    retrieval = record.get("retrieval") or {}
                    timings = record.get("timings") or {}
                    provider = generation.get("provider") or config.get("provider") or "gemini"
                    model = generation.get("model") or config.get("model") or "unknown"

                    answer_text = record.get("answer")
                    if answer_text is None or not str(answer_text).strip():
                        answer_text = record.get("error") or "No answer was generated for this question."
                    answer_text = str(answer_text)

                    answer_status = record.get("answer_status")
                    generation_status = record.get("generation_status") or "completed"
                    citations = _extract_citation_list(record)
                    evidence = retrieval.get("evidence") or []
                    retrieval_meta = {
                        "scope": retrieval.get("scope"),
                        "found": retrieval.get("found"),
                        "confidence": retrieval.get("confidence"),
                        "strength": retrieval.get("strength"),
                        "warnings": retrieval.get("warnings") or [],
                        "keys": retrieval.get("keys") or {},
                        "stats": retrieval.get("stats") or {},
                        "table_enrichments": record.get("table_enrichments") or [],
                    }
                    generation_meta = {
                        "provider": provider,
                        "model": model,
                        "model_version": generation.get("model_version"),
                        "usage": generation.get("usage") or {},
                        "key_alias": generation.get("key_alias"),
                        "attempts": generation.get("attempts") or [],
                        "latency_ms": generation.get("latency_ms"),
                        "skipped_api_call": generation.get("skipped_api_call"),
                        "reason": generation.get("reason"),
                        "error_category": generation.get("error_category"),
                        "prompt_version": generation.get("prompt_version"),
                        "timings": timings,
                    }
                    latency_ms = timings.get("total_ms")
                    try:
                        latency_ms = int(round(float(latency_ms))) if latency_ms is not None else None
                    except (TypeError, ValueError):
                        latency_ms = None

                    processed_at = record.get("processed_at") or _utc_now().isoformat()
                    conversation_id = _new_id()
                    title = f"{qid} · {question[:70]}" if qid else question[:80]
                    metadata = {
                        "source": "answer_generation_jsonl",
                        "source_key": source_key,
                        "source_file": path.name,
                        "question_id": qid,
                        "attempt_number": record.get("attempt_number"),
                        "run_id": record.get("run_id"),
                        "imported_at": _utc_now().isoformat(),
                    }

                    try:
                        cur.execute(
                            """
                            INSERT INTO chat_conversations
                                (conversation_id, title, created_at, updated_at,
                                 last_provider, last_model, metadata)
                            VALUES (%s, %s, %s::timestamptz, %s::timestamptz, %s, %s, %s)
                            """,
                            (
                                conversation_id,
                                title[:120],
                                processed_at,
                                processed_at,
                                provider,
                                model,
                                Json(metadata),
                            ),
                        )
                        user_message_id = _new_id()
                        assistant_message_id = _new_id()
                        cur.execute(
                            """
                            INSERT INTO chat_messages
                                (message_id, conversation_id, role, content,
                                 provider, model, metadata, created_at)
                            VALUES (%s, %s, 'user', %s, %s, %s, %s, %s::timestamptz)
                            """,
                            (
                                user_message_id,
                                conversation_id,
                                question,
                                provider,
                                model,
                                Json({"source": "answer_generation_jsonl", "question_id": qid}),
                                processed_at,
                            ),
                        )
                        cur.execute(
                            """
                            INSERT INTO chat_messages
                                (message_id, conversation_id, role, content,
                                 provider, model, answer_status, generation_status,
                                 citations, evidence, retrieval_meta, generation_meta,
                                 error, latency_ms, metadata, created_at)
                            VALUES (%s, %s, 'assistant', %s, %s, %s, %s, %s, %s, %s,
                                    %s, %s, %s, %s, %s, %s::timestamptz)
                            """,
                            (
                                assistant_message_id,
                                conversation_id,
                                answer_text,
                                provider,
                                model,
                                answer_status,
                                generation_status,
                                Json(citations),
                                Json(evidence),
                                Json(retrieval_meta),
                                Json(generation_meta),
                                record.get("error"),
                                latency_ms,
                                Json(
                                    {
                                        "source": "answer_generation_jsonl",
                                        "question_id": qid,
                                        "citation_validation": record.get(
                                            "citation_validation"
                                        ),
                                        "timings": timings,
                                    }
                                ),
                                processed_at,
                            ),
                        )
                        conn.commit()
                        stats["conversations_imported"] += 1
                    except Exception as exc:  # noqa: BLE001
                        conn.rollback()
                        stats["errors"].append(
                            f"{path.name}:{qid}: {type(exc).__name__}: {exc}"
                        )

    if verbose and stats["conversations_imported"]:
        log.info(
            "Imported %d existing answer conversation(s) from %s",
            stats["conversations_imported"],
            ANSWER_GENERATION_DIR,
        )
    return stats


def count_conversations() -> int:
    with _connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM chat_conversations")
            return int(cur.fetchone()[0])
