"""
RBI Circular Preprocessing -> Chunking -> Embedding -> PostgreSQL/pgvector
Storage Pipeline (CLI).

File: run_pipeline.py  (project root)

Usage examples
--------------
    # first 10 circulars (default)
    .\\venv\\Scripts\\python.exe run_pipeline.py --limit 10

    # a single circular by its RBI circular id
    .\\venv\\Scripts\\python.exe run_pipeline.py --circular-ids 13744

    # several circular ids
    .\\venv\\Scripts\\python.exe run_pipeline.py --circular-ids 13744,13743,13730

    # every preprocessed circular available on disk
    .\\venv\\Scripts\\python.exe run_pipeline.py --all

    # verification only (no re-processing)
    .\\venv\\Scripts\\python.exe run_pipeline.py --limit 10 --verify-only

This stage stops at storage + verification. It does NOT do retrieval.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime

from src.pipeline import db, repository, verification
from src.pipeline.config import PIPELINE_REPORTS_DIR
from src.pipeline.document_loader import discover
from src.pipeline.logging_utils import setup_logger
from src.pipeline.orchestrator import Orchestrator


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="RBI circular preprocess -> chunk -> embed -> pgvector storage")
    p.add_argument("--scope", choices=["active", "withdrawn", "both"], default="active")
    p.add_argument("--limit", type=int, default=10, help="Number of circulars to process (default 10)")
    p.add_argument("--circular-ids", type=str, default=None, help="Comma-separated RBI circular ids or doc_uids")
    p.add_argument("--all", action="store_true", help="Process all available preprocessed circulars")
    p.add_argument("--force", action="store_true", help="Re-process even if a checkpoint says done")
    p.add_argument("--rechunk", action="store_true", help="Force re-chunk and re-embed (keeps image preprocessing)")
    p.add_argument("--reembed", action="store_true", help="Force re-embed only (keeps existing chunks)")
    p.add_argument("--workers", type=int, default=1, help="Parallel document workers (default 1)")
    p.add_argument("--verify-only", action="store_true", help="Skip processing; only run verification")
    return p


def main() -> int:
    args = build_parser().parse_args()
    logger = setup_logger()

    ids = [x.strip() for x in args.circular_ids.split(",")] if args.circular_ids else None
    docs = discover(scope=args.scope, limit=args.limit, circular_ids=ids, all_docs=args.all)
    if not docs:
        logger.error("No preprocessed circulars found for the given selection. Run run_preprocessing.py first.")
        return 2

    doc_uids = [d.doc_uid for d in docs]
    logger.info("Selected %d circular(s): %s", len(docs), ", ".join(doc_uids))

    summary = {"total": len(docs), "ok": 0, "failed": 0, "results": []}
    if not args.verify_only:
        orch = Orchestrator(
            force=args.force,
            force_chunks=args.rechunk,
            force_embeddings=args.reembed,
        )
        try:
            summary = orch.run(docs, workers=args.workers)
        finally:
            orch.close()

    # Verification
    conn = db.connect()
    try:
        db.ensure_schema()
        rep = verification.verify(conn, doc_uids)
        # mark VERIFIED only for docs whose processing actually succeeded
        if args.verify_only:
            ok_uids = set(doc_uids)
        else:
            ok_uids = {
                r["doc_uid"]
                for r in summary.get("results", [])
                if r.get("status") == "OK"
            }
        for d in docs:
            if d.doc_uid not in ok_uids:
                continue
            try:
                repository.set_stage(conn, d.doc_uid, "VERIFIED")
            except Exception as exc:  # noqa: BLE001
                logger.warning("[%s] could not mark VERIFIED: %s", d.doc_uid, exc)

        # Stage-run ledger snapshot for this run.
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT status, COUNT(*), COALESCE(ROUND(AVG(duration_ms)), 0)::int
                    FROM pipeline_stage_runs
                    WHERE doc_uid = ANY(%s)
                    GROUP BY status ORDER BY status
                    """,
                    (doc_uids,),
                )
                for status, n, avg_ms in cur.fetchall():
                    logger.info("Stage runs: %-8s count=%d avg=%dms", status, n, avg_ms)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not summarise stage runs: %s", exc)
    finally:
        conn.close()

    PIPELINE_REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    report_path = PIPELINE_REPORTS_DIR / f"storage_verification_{stamp}.md"
    report_path.write_text(verification.to_markdown(rep), encoding="utf-8")

    logger.info("=== PIPELINE SUMMARY === total=%d ok=%d failed=%d chunks=%d embedded=%d failed_images=%d",
                summary["total"], summary["ok"], summary["failed"],
                rep.get("total_chunks", 0), rep.get("embedded_chunks", 0), rep.get("failed_images", 0))
    logger.info("Verification report: %s", report_path)
    logger.info("Overall verification: %s", "PASS" if rep["ok"] else "FAIL")
    for c in rep["checks"]:
        if not c["pass"]:
            logger.warning("  FAILED CHECK: %s -> %s", c["check"], c["detail"])
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())