"""
Retrieval evaluation harness.
File: src/retrieval/evaluation.py

Runs every question in ``evaluation/qa_set.csv`` through the retrieval engine and
reports recall / MRR / refusal.  It does not generate answers, so it measures
retrieval quality in isolation - exactly what the next phase needs before any
LLM is involved.

Expected CSV columns (header required):
    qid, question, expected_circular_id, expected_section, expected_chunk_id,
    category, difficulty, answerable, notes
Only ``question`` is mandatory; ``answerable=no`` rows test the refusal gate.
"""

from __future__ import annotations

import csv
import logging
import statistics
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.pipeline.config import PIPELINE_REPORTS_DIR

log = logging.getLogger("retrieval.evaluation")


def load_qa_set(path: Path) -> List[Dict[str, str]]:
    if not path.exists():
        raise FileNotFoundError(f"Evaluation file not found: {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames or "question" not in reader.fieldnames:
            raise ValueError(
                "Evaluation CSV must have a 'question' column. "
                f"Found: {reader.fieldnames}"
            )
        rows = []
        for row in reader:
            question = (row.get("question") or "").strip()
            if not question:
                continue
            row["question"] = question
            row["answerable"] = (row.get("answerable") or "yes").strip().lower()
            rows.append(row)
    if not rows:
        raise ValueError(f"No questions found in {path}")
    return rows


def _rank_of(result: Dict[str, Any], expected_circular_id: str) -> Optional[int]:
    expected = str(expected_circular_id).strip()
    for position, item in enumerate(result.get("evidence", []), start=1):
        if str(item.get("circular_id") or "").strip() == expected:
            return position
    return None


def _chunk_rank(result: Dict[str, Any], expected_chunk_id: str) -> Optional[int]:
    expected = str(expected_chunk_id).strip()
    for position, item in enumerate(result.get("evidence", []), start=1):
        if str(item.get("chunk_id") or "").strip() == expected:
            return position
    return None


def evaluate(
    engine,
    qa_path: Path,
    top_k: int = 5,
    rerank: Optional[bool] = None,
    report_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    rows = load_qa_set(qa_path)
    details: List[Dict[str, Any]] = []
    latencies: List[float] = []

    for row in rows:
        started = time.perf_counter()
        error = None
        result: Dict[str, Any] = {}
        try:
            result = engine.retrieve(row["question"], final_k=max(top_k, 10), rerank=rerank)
        except Exception as exc:  # noqa: BLE001
            error = str(exc)
        elapsed_ms = (time.perf_counter() - started) * 1000
        latencies.append(elapsed_ms)

        answerable = row["answerable"] not in ("no", "false", "0", "n")
        expected = (row.get("expected_circular_id") or "").strip()
        expected_chunk = (row.get("expected_chunk_id") or "").strip()

        rank = _rank_of(result, expected) if expected else None
        chunk_rank = _chunk_rank(result, expected_chunk) if expected_chunk else None
        top1 = (result.get("evidence") or [{}])[0].get("circular_id")

        if answerable:
            hit = bool(rank and rank <= top_k)
        else:
            hit = not result.get("found", False)

        details.append(
            {
                "qid": row.get("qid", ""),
                "question": row["question"],
                "category": row.get("category", ""),
                "difficulty": row.get("difficulty", ""),
                "answerable": "yes" if answerable else "no",
                "expected_circular_id": expected,
                "expected_chunk_id": expected_chunk,
                "top1_circular_id": top1,
                "rank": rank,
                "chunk_rank": chunk_rank,
                "confidence": result.get("confidence"),
                "found": result.get("found"),
                "hit": hit,
                "latency_ms": round(elapsed_ms, 1),
                "error": error,
            }
        )

    answerable_rows = [d for d in details if d["answerable"] == "yes" and not d["error"]]
    unanswerable_rows = [d for d in details if d["answerable"] == "no" and not d["error"]]

    def recall(at: int) -> Optional[float]:
        if not answerable_rows:
            return None
        return sum(1 for d in answerable_rows if d["rank"] and d["rank"] <= at) / len(
            answerable_rows
        )

    mrr_values = [
        1.0 / d["rank"]
        for d in answerable_rows
        if d["rank"] is not None and d["rank"] <= 10
    ]
    mrr = sum(mrr_values) / len(answerable_rows) if answerable_rows else None

    chunk_rows = [d for d in answerable_rows if d["expected_chunk_id"]]
    chunk_hit = (
        sum(1 for d in chunk_rows if d["chunk_rank"] and d["chunk_rank"] <= top_k)
        / len(chunk_rows)
        if chunk_rows
        else None
    )

    refusal_rate = (
        sum(1 for d in unanswerable_rows if not d["found"]) / len(unanswerable_rows)
        if unanswerable_rows
        else None
    )

    summary = {
        "questions": len(details),
        "answerable": len(answerable_rows),
        "unanswerable": len(unanswerable_rows),
        "errors": sum(1 for d in details if d["error"]),
        f"recall@{top_k}": recall(top_k),
        "recall@1": recall(1),
        "recall@10": recall(10),
        "mrr@10": mrr,
        f"chunk_hit@{top_k}": chunk_hit,
        "refusal_rate": refusal_rate,
        "latency_avg_ms": round(statistics.mean(latencies), 1) if latencies else 0,
        "latency_p95_ms": round(
            statistics.quantiles(latencies, n=20)[-1], 1
        )
        if len(latencies) >= 20
        else round(max(latencies), 1)
        if latencies
        else 0,
        "rerank": rerank,
    }

    report_dir = report_dir or PIPELINE_REPORTS_DIR
    report_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    md_path = report_dir / f"retrieval_eval_{stamp}.md"
    csv_path = report_dir / f"retrieval_eval_{stamp}.csv"
    md_path.write_text(to_markdown(summary, details, top_k), encoding="utf-8")
    _write_details_csv(csv_path, details)

    summary["report_md"] = str(md_path)
    summary["report_csv"] = str(csv_path)
    summary["details"] = details
    return summary


def _write_details_csv(path: Path, details: List[Dict[str, Any]]) -> None:
    if not details:
        return
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(details[0].keys()))
        writer.writeheader()
        writer.writerows(details)


def _fmt(value: Optional[float], digits: int = 3) -> str:
    if value is None:
        return "n/a"
    return f"{value:.{digits}f}"


def to_markdown(
    summary: Dict[str, Any], details: List[Dict[str, Any]], top_k: int
) -> str:
    lines = [
        "# Retrieval evaluation",
        "",
        f"- Questions: **{summary['questions']}** "
        f"(answerable {summary['answerable']}, unanswerable {summary['unanswerable']})",
        f"- Reranker: **{'on' if summary['rerank'] is not False else 'off'}**",
        f"- Recall@{top_k}: **{_fmt(summary[f'recall@{top_k}'])}**",
        f"- Recall@1: **{_fmt(summary['recall@1'])}** | "
        f"Recall@10: **{_fmt(summary['recall@10'])}**",
        f"- MRR@10: **{_fmt(summary['mrr@10'])}**",
        f"- Chunk hit@{top_k}: **{_fmt(summary[f'chunk_hit@{top_k}'])}**",
        f"- Refusal rate (unanswerable): **{_fmt(summary['refusal_rate'])}**",
        f"- Latency: avg **{summary['latency_avg_ms']} ms**, "
        f"p95 **{summary['latency_p95_ms']} ms**",
        "",
        "## Per-question results",
        "",
        "| qid | question | expected | top-1 | rank | confidence | result |",
        "| :--- | :--- | :--- | :--- | ---: | ---: | :--- |",
    ]
    for d in details:
        question = d["question"].replace("|", "/")
        if len(question) > 70:
            question = question[:67] + "..."
        expected = d["expected_circular_id"] or "-"
        if d["answerable"] == "no":
            outcome = "refused" if not d["found"] else "ANSWERED (should refuse)"
        else:
            outcome = "hit" if d["hit"] else "MISS"
        if d["error"]:
            outcome = f"ERROR: {d['error']}"
        lines.append(
            f"| {d['qid'] or '-'} | {question} | {expected} | "
            f"{d['top1_circular_id'] or '-'} | {d['rank'] or '-'} | "
            f"{_fmt(d['confidence'])} | {outcome} |"
        )
    lines += [
        "",
        "> Retrieval only - no answer was generated. "
        "Thresholds are provisional until this set has 30-50 verified questions.",
        "",
    ]
    return "\n".join(lines)
