"""
RBI Circular Retrieval CLI (read-only, no API keys).
File: run_retrieval.py  (project root)

Usage
-----
    # search ACTIVE circulars and show ranked evidence with citations
    .\\venv\\Scripts\\python.exe run_retrieval.py ask "What are the LCR requirements for banks?"

    # same, compact JSON (for integration with the future answer layer / UI)
    .\\venv\\Scripts\\python.exe run_retrieval.py ask "What is the liquidity adjustment facility rate?" --json

    # compare without the local reranker
    .\\venv\\Scripts\\python.exe run_retrieval.py ask "..." --no-rerank

    # read-only validation of ACTIVE vs WITHDRAWN circular identity
    .\\venv\\Scripts\\python.exe run_retrieval.py audit-identity

    # measure retrieval quality on the evaluation question set
    .\\venv\\Scripts\\python.exe run_retrieval.py evaluate --qa evaluation/qa_set.csv --top-k 5

This script never writes to PostgreSQL and never calls an external API.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime

from src.pipeline import db
from src.pipeline.config import PIPELINE_REPORTS_DIR
from src.retrieval import identity
from src.retrieval.config import RetrievalConfig
from src.retrieval.evaluation import evaluate
from src.retrieval.pipeline import RetrievalEngine, format_context

SUBCOMMANDS = {"ask", "audit-identity", "evaluate"}


def _quiet_logs() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s | %(message)s")
    for name in ("pipeline.embeddings", "retrieval.reranker", "retrieval"):
        logging.getLogger(name).setLevel(logging.WARNING)
    try:  # Windows consoles default to a legacy code page; show UTF-8 titles correctly.
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass


def _print_result(result: dict, show_text: int, show_context: bool) -> None:
    status = "FOUND" if result["found"] else "NOT FOUND / WEAK EVIDENCE"
    print(f"\nQuestion : {result['query']}")
    print(f"Scope    : {result['scope']} circulars only")
    print(f"Status   : {status} (confidence={result['confidence']:.4f}, {result['strength']})")
    stats = result["stats"]
    timing = stats["latency_ms"]
    print(
        "Stats    : vector={} fts={} structured_docs={} candidates={} selected={} "
        "| ms embed={} search={} rerank={} total={}".format(
            stats["vector_hits"],
            stats["fts_hits"],
            stats["structured_docs"],
            stats["candidates"],
            stats["selected"],
            timing["embed"],
            timing["search"],
            timing["rerank"],
            timing["total"],
        )
    )

    evidence = result["evidence"]
    if not evidence:
        print("\nNo evidence returned.")
    else:
        print(f"\nEvidence ({len(evidence)} chunks):")
        for number, item in enumerate(evidence, start=1):
            reference = item.get("rbi_circular_no") or item.get("circular_number") or "-"
            scores = item["scores"]
            ident = item["identity"]
            identity_note = (
                "no withdrawn twin"
                if not ident["has_withdrawn_twin"]
                else f"withdrawn twin {ident['twin_doc_uid']} ({ident['classification']})"
            )
            print("-" * 78)
            print(f"[{number}] circular_id={item['circular_id']}  doc={item['doc_uid']}")
            print(f"    reference : {reference}")
            print(
                f"    title     : {item['title']}  (year={item['year']}, "
                f"issued={item.get('issue_date') or '-'})"
            )
            print(f"    section   : {item['section_heading']}")
            print(
                f"    chunk     : {item['chunk_id']}  type={item['chunk_type']} "
                f"tokens={item['token_count']}"
            )
            print(
                "    scores    : vector={vector} fts={fts} rrf={rrf} rerank={rerank}".format(
                    **{k: (f"{v:.4f}" if isinstance(v, (int, float)) else "n/a")
                       for k, v in scores.items()}
                )
            )
            print(f"    identity  : {identity_note}")
            text = item["text"]
            if show_text:
                snippet = text[:show_text]
                print("    text      : " + snippet.replace("\n", "\n                "))
                if len(text) > show_text:
                    print(f"                ... ({len(text) - show_text} more chars)")

    if show_context and evidence:
        print("\n--- context block for the answer layer ---")
        print(format_context(result))

    if result.get("warnings"):
        print("\nWarnings:")
        for warning in result["warnings"]:
            print(f"  - {warning}")


def _build_engine() -> RetrievalEngine:
    return RetrievalEngine(RetrievalConfig())


def cmd_ask(args) -> int:
    engine = _build_engine()
    try:
        result = engine.retrieve(
            " ".join(args.question),
            final_k=args.top_k,
            rerank=False if args.no_rerank else None,
        )
    finally:
        engine.close()
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    else:
        _print_result(result, show_text=args.show_text, show_context=args.context)
    return 0


def cmd_audit(args) -> int:
    conn = db.connect()
    try:
        report = identity.audit(conn)
    finally:
        conn.close()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        markdown = identity.audit_to_markdown(report)
        print(markdown)
        if args.save:
            PIPELINE_REPORTS_DIR.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            path = PIPELINE_REPORTS_DIR / f"identity_audit_{stamp}.md"
            path.write_text(markdown, encoding="utf-8")
            print(f"Saved: {path}")
    return 0 if report["ok"] else 1


def cmd_evaluate(args) -> int:
    from pathlib import Path

    engine = _build_engine()
    try:
        summary = evaluate(
            engine,
            Path(args.qa),
            top_k=args.top_k,
            rerank=False if args.no_rerank else None,
        )
    finally:
        engine.close()

    print("\n=== RETRIEVAL EVALUATION ===")
    for key in (
        "questions",
        "answerable",
        "unanswerable",
        "errors",
        f"recall@{args.top_k}",
        "recall@1",
        "recall@10",
        "mrr@10",
        f"chunk_hit@{args.top_k}",
        "refusal_rate",
        "latency_avg_ms",
        "latency_p95_ms",
    ):
        value = summary.get(key)
        print(f"  {key:<22}: {value}")
    misses = [d for d in summary["details"] if d["answerable"] == "yes" and not d["hit"]]
    if misses:
        print("\nMisses:")
        for d in misses:
            print(
                f"  - {d['qid'] or '?'}: expected circular {d['expected_circular_id']}, "
                f"rank={d['rank']} (got {d['top1_circular_id']}) :: {d['question'][:80]}"
            )
    print(f"\nReport: {summary['report_md']}")
    print(f"Details: {summary['report_csv']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="RBI circular retrieval (ACTIVE only, local models, no API keys)"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    ask = sub.add_parser("ask", help="Retrieve ranked evidence for a question")
    ask.add_argument("question", nargs="+", help="The question text")
    ask.add_argument("--json", action="store_true", help="Print the full result as JSON")
    ask.add_argument("--no-rerank", action="store_true", help="Skip the local reranker")
    ask.add_argument("--top-k", type=int, default=None, help="Evidence chunks to return")
    ask.add_argument(
        "--show-text", type=int, default=700, help="Chars of each chunk to print (0 = all)"
    )
    ask.add_argument("--context", action="store_true", help="Also print the LLM context block")
    ask.set_defaults(func=cmd_ask)

    audit = sub.add_parser(
        "audit-identity", help="Read-only ACTIVE/WITHDRAWN circular identity report"
    )
    audit.add_argument("--json", action="store_true")
    audit.add_argument("--save", action="store_true", help="Save the Markdown report")
    audit.set_defaults(func=cmd_audit)

    ev = sub.add_parser("evaluate", help="Run retrieval against the evaluation CSV")
    ev.add_argument("--qa", default="evaluation/qa_set.csv", help="Path to QA CSV")
    ev.add_argument("--top-k", type=int, default=5, help="Recall@k cutoff (default 5)")
    ev.add_argument("--no-rerank", action="store_true")
    ev.set_defaults(func=cmd_evaluate)
    return parser


def main(argv=None) -> int:
    _quiet_logs()
    argv = list(sys.argv[1:] if argv is None else argv)
    # Allow: run_retrieval.py "some question"  (implicit `ask`).
    if argv and argv[0] not in SUBCOMMANDS and not argv[0].startswith("-"):
        argv = ["ask"] + argv
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
