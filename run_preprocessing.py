"""
========================================================================================
MASTER MODULAR PREPROCESSING & POSTGRESQL RUNNER
File: run_preprocessing.py
========================================================================================
PURPOSE:
Executes modular preprocessing across:
  - Active Notifications having HTML (years 2025-2026)
  - Withdrawn Circulars strictly from years 2025 to 2026

USAGE EXAMPLES:
  # 1. Run curated 5-circular test suite (covers flat tables, 38 images, merged cells,
  #    PDF-heavy Basel III covering letter, and withdrawn 2025 circulars)
  python run_preprocessing.py --sample-suite

  # 2. Run first N circulars sequentially
  python run_preprocessing.py --limit 5 --scope both

  # 3. Run all scoped 2025-2026 circulars and load into PostgreSQL
  python run_preprocessing.py --all --load-pg
========================================================================================
"""

import argparse
import re
import time
from pathlib import Path
from typing import List

import requests
from bs4 import BeautifulSoup

from src.preprocessing.agent_router import AgentRouter
from src.preprocessing.checkpoint import CheckpointManager, setup_logger
from src.preprocessing.config import (
    PREPROCESS_CHECKPOINT_FILE,
    PREPROCESS_LOG_FILE,
    PROJECT_ROOT,
    PgConfig,
    ensure_directories,
)
from src.preprocessing.image_extractor import detect_css_watermark, extract_images_from_html
from src.preprocessing.markdown_assembler import PreprocessedDocument, assemble_and_save_document
from src.preprocessing.pg_loader import load_json_packets_to_pg
from src.preprocessing.source_router import CircularTask, select_tasks
from src.preprocessing.table_extractor import extract_tables_from_html
from src.preprocessing.text_cleaner import (
    build_synthetic_metadata_card,
    extract_clean_pdf_text,
    html_dom_to_markdown_blocks,
)


def _strip_anchor_tokens(text: str) -> str:
    """Produces clean plain text without Markdown/HTML anchor syntax for analytics."""
    no_links = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    no_markers = re.sub(r"\[\[(?:IMAGE|TABLE)_REF:[^\]]+\]\]", "", no_links)
    return re.sub(r"\n{3,}", "\n\n", no_markers).strip()


def process_single_task(
    task: CircularTask,
    agent_router: AgentRouter,
    http_session: requests.Session,
    include_pdf_enclosures: bool = True,
) -> PreprocessedDocument:
    """Runs independent modular preprocessing steps for a single circular."""
    if task.source_strategy == "METADATA_CARD" or not task.html_path:
        card_text = build_synthetic_metadata_card(
            title=task.title,
            issue_date=task.issue_date,
            department=task.department,
            circular_number=task.circular_number,
            sub_category=task.sub_category,
            lifecycle_status=task.lifecycle_status,
        )
        return assemble_and_save_document(
            task=task,
            body_with_anchors=card_text,
            plain_text_clean=_strip_anchor_tokens(card_text),
            images=[],
            tables=[],
        )

    raw_html = task.html_path.read_text(encoding="utf-8", errors="replace")
    soup = BeautifulSoup(raw_html, "html.parser")
    watermark_url = detect_css_watermark(soup)

    # Step 2: Image separation, folder storage & DOM anchor mapping
    extracted_images = extract_images_from_html(
        soup=soup,
        doc_uid=task.doc_uid,
        circular_id=task.circular_id,
        lifecycle_status=task.lifecycle_status,
        circular_title=task.title,
        base_url=task.source_url,
        agent_router=agent_router,
        session=http_session,
    )

    # Step 3: Wrapper filtering, table extraction & DOM anchor mapping
    extracted_tables = extract_tables_from_html(
        soup=soup,
        doc_uid=task.doc_uid,
        circular_id=task.circular_id,
        circular_title=task.title,
        base_url=task.source_url,
        agent_router=agent_router,
    )

    # Step 4: Deterministic DOM -> Markdown text preservation
    body_md = html_dom_to_markdown_blocks(
        soup=soup,
        base_url=task.source_url,
        circular_title=task.title,
    )

    pdf_pages = None
    if include_pdf_enclosures and task.source_strategy == "HTML_COVER_PLUS_PDF" and task.pdf_path:
        pdf_body, pdf_pages = extract_clean_pdf_text(task.pdf_path)
        if pdf_body:
            body_md = (
                f"{body_md}\n\n---\n\n"
                f"## Enclosed Regulatory Document (Extracted from Official PDF — {pdf_pages} Pages)\n\n"
                f"{pdf_body}"
            )

    plain_clean = _strip_anchor_tokens(body_md)

    # Step 5: Assemble inspectable Markdown + PostgreSQL-ready JSON packet
    return assemble_and_save_document(
        task=task,
        body_with_anchors=body_md,
        plain_text_clean=plain_clean,
        images=extracted_images,
        tables=extracted_tables,
        watermark_url=watermark_url,
        pdf_page_count=pdf_pages,
    )


def run(args: argparse.Namespace) -> None:
    ensure_directories()
    logger = setup_logger()
    checkpoint = CheckpointManager()
    agent_router = AgentRouter()
    pg_cfg = PgConfig()

    years = tuple(int(y.strip()) for y in args.years.split(",") if y.strip().isdigit())
    uids = [u.strip() for u in args.uids.split(",") if u.strip()] if args.uids else None
    limit = None if args.all else args.limit

    tasks = select_tasks(
        scope=args.scope,
        years=years,
        limit=limit,
        sample_suite=args.sample_suite,
        uids=uids,
        withdrawn_html_only=args.withdrawn_html_only,
    )

    logger.info(
        "Selected %d circular tasks (scope=%s, years=%s, sample_suite=%s, limit=%s)",
        len(tasks),
        args.scope,
        years,
        args.sample_suite,
        limit,
    )

    session = requests.Session()
    newly_processed = 0
    skipped = 0
    failed = 0
    json_packets_for_pg: List[Path] = []

    t_start = time.time()
    for idx, task in enumerate(tasks, start=1):
        if not args.force and checkpoint.is_preprocessed(task.doc_uid):
            rec = checkpoint.get(task.doc_uid)
            logger.info(
                "[%d/%d] SKIP (Already Preprocessed) %s -> %s",
                idx,
                len(tasks),
                task.doc_uid,
                rec.get("markdown_path"),
            )
            skipped += 1
            if rec and rec.get("json_path"):
                json_packets_for_pg.append(PROJECT_ROOT / rec["json_path"])
            continue

        t0 = time.time()
        try:
            packet = process_single_task(
                task=task,
                agent_router=agent_router,
                http_session=session,
                include_pdf_enclosures=not args.html_only_no_pdf_enclosure,
            )
            dur = round(time.time() - t0, 3)

            summary = {
                "circular_id": packet.circular_id,
                "lifecycle_status": packet.lifecycle_status,
                "year": packet.year,
                "source_strategy": packet.source_strategy,
                "images_extracted": packet.image_count,
                "tables_extracted": packet.table_count,
                "has_complex_tables": packet.has_complex_tables,
                "has_withdrawn_watermark": packet.has_withdrawn_watermark,
                "markdown_path": packet.markdown_path,
                "json_path": packet.json_path,
                "markdown_bytes": len(packet.clean_markdown.encode("utf-8")),
                "content_sha256": packet.content_sha256,
                "duration_seconds": dur,
            }
            checkpoint.mark_preprocessed(task.doc_uid, summary)
            json_packets_for_pg.append(PROJECT_ROOT / packet.json_path)
            newly_processed += 1
            logger.info(
                "[%d/%d] PREPROCESSED %s | strategy=%s | imgs=%d | tbls=%d (merged=%s) | md=%s | %.2fs",
                idx,
                len(tasks),
                task.doc_uid,
                packet.source_strategy,
                packet.image_count,
                packet.table_count,
                packet.has_complex_tables,
                packet.markdown_path,
                dur,
            )
        except Exception as exc:
            failed += 1
            checkpoint.mark_failed(
                task.doc_uid,
                str(exc),
                {"circular_id": task.circular_id, "lifecycle_status": task.lifecycle_status},
            )
            logger.exception("[%d/%d] FAILED %s: %s", idx, len(tasks), task.doc_uid, exc)

    # Step 6: Load into PostgreSQL if requested or if credentials are present
    pg_result = {"loaded": 0}
    if args.load_pg or pg_cfg.is_configured:
        pending_for_pg = [
            jp for jp in json_packets_for_pg
            if args.force or not checkpoint.is_db_saved(jp.stem)
        ]
        if pending_for_pg:
            pg_result = load_json_packets_to_pg(pending_for_pg, pg_cfg, logger)
            for uid in pg_result.get("loaded_uids", []):
                checkpoint.mark_db_saved(uid)
    else:
        logger.info(
            "PostgreSQL step staged: configure .env (PGUSER, PGPASSWORD, PGDATABASE) "
            "and re-run with --load-pg to persist into PostgreSQL."
        )

    total_sec = round(time.time() - t_start, 2)
    logger.info(
        "=== PREPROCESSING SUMMARY === total=%d | new=%d | skipped=%d | failed=%d | pg_loaded=%d | elapsed=%.2fs",
        len(tasks),
        newly_processed,
        skipped,
        failed,
        pg_result.get("loaded", 0),
        total_sec,
    )
    logger.info("Log File       : %s", PREPROCESS_LOG_FILE.relative_to(PROJECT_ROOT))
    logger.info("Checkpoint File: %s", PREPROCESS_CHECKPOINT_FILE.relative_to(PROJECT_ROOT))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Modular RBI Circulars Preprocessing & PostgreSQL Loader")
    parser.add_argument("--sample-suite", action="store_true", help="Run curated 5-circular verification suite")
    parser.add_argument("--limit", type=int, default=5, help="Max circulars to process (default 5)")
    parser.add_argument("--all", action="store_true", help="Process all circulars in target scope")
    parser.add_argument("--scope", choices=["active", "withdrawn", "both"], default="both", help="Target lifecycle scope")
    parser.add_argument("--years", type=str, default="2025,2026", help="Target years (default 2025,2026)")
    parser.add_argument("--uids", type=str, default=None, help="Explicit comma-separated doc_uids")
    parser.add_argument("--withdrawn-html-only", action="store_true", help="Exclude unlinked NONE withdrawn rows")
    parser.add_argument("--html-only-no-pdf-enclosure", action="store_true", help="Do not append PDF body on covering-letter circulars")
    parser.add_argument("--force", action="store_true", help="Re-process even if already checkpointed")
    parser.add_argument("--load-pg", action="store_true", help="Attempt PostgreSQL load after preprocessing")
    return parser


if __name__ == "__main__":
    run(build_parser().parse_args())
