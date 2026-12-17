"""
Metadata extraction + validation.
File: src/pipeline/metadata.py

Metadata is already produced by the Stage-2 preprocessing (frontmatter +
JSON packet). This module normalises it into one canonical dict and validates
required fields WITHOUT inventing anything: missing values stay ``None``.
"""

from __future__ import annotations

from typing import Any, Dict, List

from .document_loader import DocumentRecord

REQUIRED_FIELDS = ["doc_uid", "title", "lifecycle_status", "year"]
RECOMMENDED_FIELDS = ["circular_id", "issue_date", "source_url", "pdf_url", "department"]


def build_metadata(doc: DocumentRecord) -> Dict[str, Any]:
    """Canonical, flattened metadata for storage and downstream use."""
    m = doc.metadata
    return {
        "doc_uid": doc.doc_uid,
        "circular_id": doc.circular_id,
        "lifecycle_status": doc.lifecycle_status,
        "year": doc.year,
        "sub_category": m.get("sub_category"),
        "title": m.get("title"),
        "issue_date": m.get("issue_date"),
        "circular_number": m.get("circular_number"),
        "rbi_circular_no": m.get("rbi_circular_no"),
        "department": m.get("department"),
        "addressed_to": m.get("addressed_to"),
        "source_url": m.get("source_url"),
        "pdf_url": m.get("pdf_url"),
        "format_classification": m.get("format_classification"),
        "source_strategy": m.get("source_strategy"),
        "document_name": doc.markdown_path.name,
        "pdf_page_count": m.get("pdf_page_count"),
        "image_count": m.get("image_count", len(doc.images)),
        "table_count": m.get("table_count", len(doc.tables)),
        "has_withdrawn_watermark": m.get("has_withdrawn_watermark"),
        "content_sha256": m.get("content_sha256"),
        # extraction status carried from preprocessing
        "extraction_status": "PREPROCESSED",
    }


def validate_metadata(doc: DocumentRecord) -> List[str]:
    """Returns a list of human-readable validation problems (empty = valid)."""
    m = build_metadata(doc)
    issues: List[str] = []
    for f in REQUIRED_FIELDS:
        if m.get(f) in (None, "", 0):
            issues.append(f"missing required metadata: {f}")
    for f in RECOMMENDED_FIELDS:
        if m.get(f) in (None, ""):
            issues.append(f"missing recommended metadata: {f}")
    if not doc.clean_markdown.strip():
        issues.append("empty clean_markdown")
    return issues