"""
========================================================================================
TARGET CORPUS FILTER & SOURCE ROUTER
File: src/preprocessing/source_router.py
========================================================================================
PURPOSE:
Loads records from data/active_notifications.json and data/all_withdrawn_circulars.json,
strictly enforces the requested scope:
  - Active notifications that have HTML (years 2025-2026)
  - Withdrawn circulars strictly from years 2025 to 2026
and classifies each document's extraction strategy (HTML_PRIMARY, HTML_COVER_PLUS_PDF,
or METADATA_CARD).
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from .config import ACTIVE_CATALOG_JSON, PROJECT_ROOT, WITHDRAWN_CATALOG_JSON

# Curated 5-circular test suite covering every structural edge case:
# 1. Standard active HTML + flat tables (13752)
# 2. Active HTML with 38 inline diagram images + merged tables (13730)
# 3. Active PDF-heavy Master Circular with short HTML covering letter (12815)
# 4. Withdrawn 2025 HTML with 3 tables (7 merged cells) + CSS watermark (13065)
# 5. Withdrawn 2025 HTML with inline diagram image + nested lists (12816)
SAMPLE_SUITE_UIDS = [
    "active_13752",
    "active_13730",
    "active_12815",
    "withdrawn_13065",
    "withdrawn_12816",
]


@dataclass
class CircularTask:
    """Normalized preprocessing task descriptor decoupled from raw catalog schemas."""

    doc_uid: str
    circular_id: Optional[str]
    lifecycle_status: str  # "ACTIVE" or "WITHDRAWN"
    sub_category: str
    year: int
    issue_date: str
    circular_number: str
    rbi_circular_no: str
    title: str
    department: str
    addressed_to: str
    source_url: str
    pdf_url: str
    format_classification: str
    source_strategy: str  # "HTML_PRIMARY", "HTML_COVER_PLUS_PDF", "METADATA_CARD"
    html_path: Optional[Path]
    pdf_path: Optional[Path]
    html_text_chars: int
    pdf_text_chars: int


def _resolve_path(rel_path: Optional[str]) -> Optional[Path]:
    if not rel_path:
        return None
    p = Path(rel_path)
    if not p.is_absolute():
        p = PROJECT_ROOT / p
    return p if p.is_file() else None


def _extract_year(date_str: str, fallback: int = 0) -> int:
    m = re.search(r"\b(20\d{2})\b", str(date_str or ""))
    return int(m.group(1)) if m else fallback


def _decide_strategy(has_html: bool, html_chars: int, pdf_chars: int, pdf_path: Optional[Path]) -> str:
    if not has_html:
        return "METADATA_CARD"
    if pdf_path and pdf_chars > max(int(html_chars * 1.3), html_chars + 1500):
        return "HTML_COVER_PLUS_PDF"
    return "HTML_PRIMARY"


def load_active_tasks(years: tuple[int, ...] = (2025, 2026)) -> List[CircularTask]:
    """Loads active notifications having valid HTML on disk for target years."""
    if not ACTIVE_CATALOG_JSON.is_file():
        return []
    rows = json.loads(ACTIVE_CATALOG_JSON.read_text(encoding="utf-8"))
    tasks: List[CircularTask] = []

    for r in rows:
        yr = int(r.get("year") or _extract_year(r.get("notification_date", "")))
        if years and yr not in years:
            continue

        html_path = _resolve_path(r.get("html_local_path"))
        if not (r.get("has_html") and html_path):
            continue

        pdf_path = _resolve_path(r.get("pdf_local_path"))
        h_chars = int(r.get("html_text_chars") or 0)
        p_chars = int(r.get("pdf_text_chars") or 0)
        cid = str(r["circular_id"])

        tasks.append(
            CircularTask(
                doc_uid=f"active_{cid}",
                circular_id=cid,
                lifecycle_status="ACTIVE",
                sub_category=f"Notifications_{yr}",
                year=yr,
                issue_date=r.get("notification_date", ""),
                circular_number=r.get("circular_number", ""),
                rbi_circular_no=r.get("rbi_circular_no", ""),
                title=r.get("title", ""),
                department=r.get("department", ""),
                addressed_to=r.get("addressed_to", ""),
                source_url=r.get("url", ""),
                pdf_url=r.get("pdf_url", ""),
                format_classification=r.get("format_classification", "BOTH"),
                source_strategy=_decide_strategy(True, h_chars, p_chars, pdf_path),
                html_path=html_path,
                pdf_path=pdf_path,
                html_text_chars=h_chars,
                pdf_text_chars=p_chars,
            )
        )
    return tasks


def load_withdrawn_tasks(
    years: tuple[int, ...] = (2025, 2026),
    html_only: bool = False,
) -> List[CircularTask]:
    """Loads withdrawn circulars strictly from years 2025 to 2026."""
    if not WITHDRAWN_CATALOG_JSON.is_file():
        return []
    rows = json.loads(WITHDRAWN_CATALOG_JSON.read_text(encoding="utf-8"))
    tasks: List[CircularTask] = []
    seen_uids = set()

    for r in rows:
        yr = _extract_year(r.get("date", ""))
        if yr not in years:
            continue

        html_path = _resolve_path(r.get("html_local_path"))
        has_html = bool(r.get("has_html") and html_path)
        if html_only and not has_html:
            continue

        cid = str(r["circular_id"]) if r.get("circular_id") else None
        raw_uid = f"withdrawn_{cid}" if cid else f"withdrawn_{r.get('section_key', 'misc')}_{r.get('sr_no', '0')}"
        # Guard against rare duplicate sr_no/id within withdrawn list
        doc_uid = raw_uid
        suffix = 1
        while doc_uid in seen_uids:
            suffix += 1
            doc_uid = f"{raw_uid}_{suffix}"
        seen_uids.add(doc_uid)

        pdf_path = _resolve_path(r.get("pdf_local_path"))
        h_chars = int(r.get("html_text_chars") or 0)
        p_chars = int(r.get("pdf_text_chars") or 0)

        tasks.append(
            CircularTask(
                doc_uid=doc_uid,
                circular_id=cid,
                lifecycle_status="WITHDRAWN",
                sub_category=r.get("section", ""),
                year=yr,
                issue_date=r.get("date", ""),
                circular_number=r.get("circular_number", ""),
                rbi_circular_no=r.get("rbi_circular_no", ""),
                title=r.get("subject", ""),
                department=r.get("department", ""),
                addressed_to="",
                source_url=r.get("url", ""),
                pdf_url=r.get("pdf_url", ""),
                format_classification=r.get("format_classification", "NONE"),
                source_strategy=_decide_strategy(has_html, h_chars, p_chars, pdf_path),
                html_path=html_path,
                pdf_path=pdf_path,
                html_text_chars=h_chars,
                pdf_text_chars=p_chars,
            )
        )
    return tasks


def select_tasks(
    scope: str = "both",
    years: tuple[int, ...] = (2025, 2026),
    limit: Optional[int] = None,
    sample_suite: bool = False,
    uids: Optional[List[str]] = None,
    withdrawn_html_only: bool = False,
) -> List[CircularTask]:
    """Builds the ordered execution list filtered by scope, sample-suite, UIDs, or limit."""
    all_tasks: List[CircularTask] = []
    if scope in ("active", "both"):
        all_tasks.extend(load_active_tasks(years=years))
    if scope in ("withdrawn", "both"):
        all_tasks.extend(load_withdrawn_tasks(years=years, html_only=withdrawn_html_only))

    if uids:
        uid_set = set(uids)
        by_uid = {t.doc_uid: t for t in all_tasks}
        return [by_uid[u] for u in uids if u in by_uid]

    if sample_suite:
        by_uid = {t.doc_uid: t for t in all_tasks}
        selected = [by_uid[u] for u in SAMPLE_SUITE_UIDS if u in by_uid]
        if selected:
            return selected[:limit] if limit else selected

    return all_tasks[:limit] if limit else all_tasks
