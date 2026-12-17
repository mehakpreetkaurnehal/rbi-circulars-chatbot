"""
Pipeline orchestrator.
File: src/pipeline/orchestrator.py

Runs the post-extraction stages per circular, in order, with per-document
error isolation and checkpoint-based resume:

    LOADED -> PREPROCESSED -> CHUNKED -> EMBEDDED -> STORED -> VERIFIED

Every stage attempt is written to ``pipeline_stage_runs`` with its status,
input/output reference, record counts, duration and error message.

Documents may be processed by a bounded worker pool.  Each worker owns its own
PostgreSQL connection (no shared cursors).  The embedding model is a single
process shared by all workers and guarded internally, so inference is batched
rather than duplicated.  Checkpoints and the vector cache are thread-safe.

This stage reuses the Stage-2 preprocessing outputs (JSON packets + Markdown)
and does not re-run extraction.
"""

from __future__ import annotations

import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from typing import Any, Dict, List, Optional

from . import db, repository
from .checkpoint import PipelineCheckpoint
from .chunking import Chunker, chunk_to_row
from .cleaning import clean_text
from .config import (
    CHUNK,
    CHUNKS_DIR,
    EMBED,
    ENHANCED_MARKDOWN_DIR,
    IMAGE,
    ensure_directories,
)
from .document_loader import DocumentRecord
from .embeddings import Embedder
from .image_tracking import ImageTracker
from .llm_client import LLMClient
from .metadata import build_metadata, validate_metadata

log = logging.getLogger("pipeline.orchestrator")


class Orchestrator:
    def __init__(
        self,
        force: bool = False,
        force_chunks: bool = False,
        force_embeddings: bool = False,
    ):
        ensure_directories()
        self.force = force
        self.force_chunks = force_chunks or force
        self.force_embeddings = force_embeddings or force_chunks or force
        db.ensure_schema()
        # Any RUNNING row from a previous interrupted process is stale.
        setup_conn = db.connect()
        try:
            stale = repository.close_stale_stage_runs(setup_conn)
            if stale:
                log.warning("Marked %d stale RUNNING stage row(s) as ABANDONED.", stale)
        finally:
            setup_conn.close()
        self.checkpoint = PipelineCheckpoint()
        self.llm = LLMClient(EMBED.gemini_keys, IMAGE.openrouter_keys, IMAGE.vlm_model)
        self.tracker = ImageTracker(self.llm)
        self.chunker = Chunker(CHUNK)
        self.embedder = Embedder(EMBED, self.llm)

    # ------------------------------------------------------------------ #
    # Paths + small helpers
    # ------------------------------------------------------------------ #
    def _enhanced_path(self, doc: DocumentRecord):
        folder = "withdrawn" if doc.lifecycle_status == "WITHDRAWN" else "active"
        return ENHANCED_MARKDOWN_DIR / folder / f"{doc.doc_uid}.md"

    def _chunks_path(self, doc: DocumentRecord):
        folder = "withdrawn" if doc.lifecycle_status == "WITHDRAWN" else "active"
        return CHUNKS_DIR / folder / f"{doc.doc_uid}.jsonl"

    def _set(self, conn, doc_uid: str, stage: str, **fields):
        repository.set_stage(conn, doc_uid, stage, **fields)
        self.checkpoint.set(doc_uid, stage, **fields)

    @contextmanager
    def _stage(
        self,
        conn,
        doc_uid: str,
        stage: str,
        *,
        input_ref: Optional[str] = None,
        records_in: Optional[int] = None,
    ):
        """Records a stage attempt; yields a dict the body may enrich."""
        info: Dict[str, Any] = {"output_ref": None, "records_out": None, "details": None}
        run_id = repository.start_stage_run(
            conn, doc_uid, stage, input_ref=input_ref, records_in=records_in
        )
        try:
            yield info
            repository.finish_stage_run(
                conn,
                run_id,
                "SUCCESS",
                output_ref=info["output_ref"],
                records_out=info["records_out"],
                details=info["details"],
            )
        except Exception as exc:  # noqa: BLE001
            repository.finish_stage_run(
                conn,
                run_id,
                "FAILED",
                error_message=str(exc)[:1000],
                details=info["details"],
            )
            raise

    def _skip_stage(
        self,
        conn,
        doc_uid: str,
        stage: str,
        *,
        output_ref: Optional[str] = None,
        records_out: Optional[int] = None,
    ) -> None:
        run_id = repository.start_stage_run(conn, doc_uid, stage, input_ref="resume")
        repository.finish_stage_run(
            conn, run_id, "SKIPPED", output_ref=output_ref, records_out=records_out
        )

    def _ensure_document_row(self, conn, doc: DocumentRecord) -> None:
        """Loads the document into ``circulars`` from its JSON packet if missing."""
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM circulars WHERE doc_uid = %s", (doc.doc_uid,))
            if cur.fetchone():
                return
        from src.preprocessing.pg_loader import upsert_document

        upsert_document(conn, doc.metadata)
        log.info("[%s] loaded missing document row from JSON packet.", doc.doc_uid)

    # ------------------------------------------------------------------ #
    # Per-document pipeline
    # ------------------------------------------------------------------ #
    def process_document(self, doc: DocumentRecord) -> Dict[str, Any]:
        t0 = time.perf_counter()
        result = {"doc_uid": doc.doc_uid, "circular_id": doc.circular_id, "status": "OK"}
        conn = db.connect()
        try:
            # The stage ledger has a foreign key to ``circulars``, so the
            # document row must exist BEFORE the LOADED stage run is opened.
            self._ensure_document_row(conn, doc)

            # ---- LOADED + metadata validation -------------------------
            with self._stage(
                conn, doc.doc_uid, "LOADED", input_ref=str(doc.json_path)
            ) as info:
                issues = validate_metadata(doc)
                build_metadata(doc)
                info["output_ref"] = "circulars"
                info["records_out"] = 1
                info["details"] = {"metadata_issues": issues} if issues else None
            self._set(conn, doc.doc_uid, "LOADED")
            if issues:
                log.warning("[%s] metadata issues: %s", doc.doc_uid, "; ".join(issues))

            # ---- PREPROCESSED (clean + image tracking) -----------------
            # Resume is decided by the ARTEFACT, not by the checkpoint stage:
            # the enhanced file existing and being non-empty means the work is
            # done, even if a later stage was recorded in the meantime.
            enhanced_path = self._enhanced_path(doc)
            pre_done = enhanced_path.is_file() and enhanced_path.stat().st_size > 0
            if not (pre_done and not self.force):
                with self._stage(
                    conn,
                    doc.doc_uid,
                    "PREPROCESSED",
                    input_ref=str(doc.markdown_path),
                    records_in=len(doc.images),
                ) as info:
                    enhanced, img_records = self.tracker.process_document(doc)
                    enhanced = clean_text(enhanced)
                    enhanced_path.parent.mkdir(parents=True, exist_ok=True)
                    enhanced_path.write_text(enhanced, encoding="utf-8")
                    imgs_ok = sum(1 for r in img_records if r.status == "OK")
                    imgs_failed = sum(1 for r in img_records if r.status == "FAILED")
                    repository.replace_image_extractions(
                        conn, doc.doc_uid, [r.to_dict() for r in img_records]
                    )
                    info["output_ref"] = str(enhanced_path)
                    info["records_out"] = len(img_records)
                    info["details"] = {"images_ok": imgs_ok, "images_failed": imgs_failed}
                self._set(
                    conn,
                    doc.doc_uid,
                    "PREPROCESSED",
                    images_ok=imgs_ok,
                    images_failed=imgs_failed,
                )
            else:
                enhanced = enhanced_path.read_text(encoding="utf-8")
                self._skip_stage(
                    conn, doc.doc_uid, "PREPROCESSED", output_ref=str(enhanced_path)
                )
                log.info("[%s] PREPROCESSED already done (resume).", doc.doc_uid)

            # ---- CHUNKED ----------------------------------------------
            chunk_rows: List[Dict[str, Any]]
            chunks_path = self._chunks_path(doc)
            chunks_done = chunks_path.is_file() and chunks_path.stat().st_size > 0
            if not (chunks_done and not self.force_chunks):
                with self._stage(
                    conn, doc.doc_uid, "CHUNKED", input_ref=str(enhanced_path)
                ) as info:
                    chunks = self.chunker.chunk(doc.doc_uid, enhanced)
                    chunk_rows = [chunk_to_row(doc, c) for c in chunks]
                    with open(chunks_path, "w", encoding="utf-8") as fh:
                        for row in chunk_rows:
                            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
                    repository.replace_chunks(conn, doc.doc_uid, chunk_rows)
                    info["output_ref"] = str(chunks_path)
                    info["records_out"] = len(chunk_rows)
                    info["details"] = {
                        "tokenizer": self.chunker.counter.backend,
                        "max_tokens": CHUNK.max_tokens,
                        "overlap_tokens": CHUNK.overlap_tokens,
                    }
                self._set(conn, doc.doc_uid, "CHUNKED", chunk_count=len(chunk_rows))
            else:
                chunk_rows = [
                    {
                        "chunk_id": r[0],
                        "content_sha256": r[1],
                        "chunk_text": r[2],
                    }
                    for r in repository.chunks_for_doc(conn, doc.doc_uid)
                ]
                self._skip_stage(
                    conn,
                    doc.doc_uid,
                    "CHUNKED",
                    output_ref=str(chunks_path),
                    records_out=len(chunk_rows),
                )
                log.info("[%s] CHUNKED already done (resume).", doc.doc_uid)

            # ---- EMBEDDED ---------------------------------------------
            embedded_now = repository.count_embeddings(conn, doc.doc_uid)
            # Embedding completeness is proven by the DB, not by a stage label.
            already_embedded = (
                not self.force_embeddings
                and len(chunk_rows) > 0
                and embedded_now >= len(chunk_rows)
            )
            if not already_embedded:
                with self._stage(
                    conn,
                    doc.doc_uid,
                    "EMBEDDED",
                    input_ref=f"{len(chunk_rows)} chunks",
                    records_in=len(chunk_rows),
                ) as info:
                    sha_to_vec, errors, meta = self.embedder.embed(chunk_rows)
                    updates = []
                    for row in chunk_rows:
                        vec = sha_to_vec.get(row["content_sha256"])
                        if vec is not None:
                            updates.append((db.vector_literal(vec), row["chunk_id"]))
                    repository.set_embeddings(conn, updates, meta)
                    info["output_ref"] = "circular_chunks.embedding"
                    info["records_out"] = len(updates)
                    info["details"] = {
                        "embedding_model": meta.get("embedding_model"),
                        "embedding_dim": meta.get("embedding_dim"),
                        "embedding_revision": meta.get("embedding_revision"),
                        "failed_chunks": len(errors),
                    }
                if errors:
                    log.warning("[%s] %d chunks failed embedding.", doc.doc_uid, len(errors))
                self._set(
                    conn,
                    doc.doc_uid,
                    "EMBEDDED",
                    chunk_count=len(chunk_rows),
                    embedding_count=len(updates),
                    error_message=(
                        "; ".join(f"{k}:{v}" for k, v in list(errors.items())[:5])
                        if errors
                        else None
                    ),
                )
            else:
                self._skip_stage(
                    conn,
                    doc.doc_uid,
                    "EMBEDDED",
                    output_ref="circular_chunks.embedding",
                    records_out=embedded_now,
                )
                log.info("[%s] EMBEDDED already done (resume).", doc.doc_uid)

            # ---- STORED -----------------------------------------------
            with self._stage(
                conn,
                doc.doc_uid,
                "STORED",
                input_ref=str(chunks_path),
                records_in=len(chunk_rows),
            ) as info:
                info["output_ref"] = "circular_chunks"
                info["records_out"] = len(chunk_rows)
            self._set(conn, doc.doc_uid, "STORED")

            result["chunks"] = len(chunk_rows)
            result["seconds"] = round(time.perf_counter() - t0, 2)
            return result
        except Exception as exc:  # noqa: BLE001
            try:
                repository.set_stage(
                    conn,
                    doc.doc_uid,
                    self.checkpoint.stage_of(doc.doc_uid),
                    error_message=str(exc)[:500],
                )
            except Exception:
                pass
            raise
        finally:
            try:
                conn.close()
            except Exception:
                pass

    # ------------------------------------------------------------------ #
    # Batch run (bounded parallelism)
    # ------------------------------------------------------------------ #
    def run(self, docs: List[DocumentRecord], workers: int = 1) -> Dict[str, Any]:
        summary: Dict[str, Any] = {
            "total": len(docs),
            "ok": 0,
            "failed": 0,
            "results": [],
        }
        workers = max(1, int(workers or 1))
        if workers > 1 and len(docs) > 1:
            with ThreadPoolExecutor(
                max_workers=workers, thread_name_prefix="circular"
            ) as pool:
                futures = {pool.submit(self.process_document, d): d for d in docs}
                for fut in as_completed(futures):
                    doc = futures[fut]
                    self._collect(summary, doc, fut)
        else:
            for doc in docs:
                fut = _ImmediateFuture(doc, self.process_document)
                self._collect(summary, doc, fut)
        return summary

    def _collect(self, summary, doc, fut) -> None:
        try:
            res = fut.result()
            summary["ok"] += 1
            summary["results"].append(res)
            log.info(
                "[%s] DONE chunks=%s in %ss",
                doc.doc_uid,
                res.get("chunks"),
                res.get("seconds"),
            )
        except Exception as exc:  # noqa: BLE001
            summary["failed"] += 1
            log.exception("[%s] FAILED: %s", doc.doc_uid, exc)
            summary["results"].append(
                {"doc_uid": doc.doc_uid, "status": "FAILED", "error": str(exc)[:300]}
            )

    def close(self):
        try:
            self.embedder.close()
        except Exception:
            pass


class _ImmediateFuture:
    """Tiny adapter so the sequential path shares the future-based collector."""

    def __init__(self, doc, fn):
        self._doc = doc
        self._fn = fn

    def result(self):
        return self._fn(self._doc)
