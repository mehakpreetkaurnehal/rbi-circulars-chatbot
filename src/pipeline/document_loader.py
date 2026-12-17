"""
Document loader.
File: src/pipeline/document_loader.py

Reads the JSON packets already produced by the Stage-2 preprocessing
(``data/processed/json/<active|withdrawn>/<doc_uid>.json``) and exposes them as
:class:`DocumentRecord` objects, in the SAME order the preprocessing used
(derived from the catalog files), so "first N" is deterministic.

Nothing here re-extracts content; it only loads existing outputs.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import PROCESSED_JSON_DIR, PROCESSED_MARKDOWN_DIR, DATA_DIR


@dataclass
class DocumentRecord:
    doc_uid: str
    circular_id: Optional[str]
    lifecycle_status: str
    year: Optional[int]
    metadata: Dict[str, Any]
    clean_markdown: str
    markdown_path: Path
    json_path: Path
    images: List[Dict[str, Any]] = field(default_factory=list)
    tables: List[Dict[str, Any]] = field(default_factory=list)


def _catalog_order(scope: str) -> List[str]:
    """doc_uid order for the requested scope, mirroring preprocessing selection."""
    order: List[str] = []
    if scope in ("active", "both"):
        cat = json.loads((DATA_DIR / "active_notifications.json").read_text(encoding="utf-8"))
        for r in cat:
            yr = int(r.get("year") or 0)
            if yr in (2025, 2026) and r.get("has_html"):
                order.append(f"active_{r['circular_id']}")
    if scope in ("withdrawn", "both"):
        cat = json.loads((DATA_DIR / "all_withdrawn_circulars.json").read_text(encoding="utf-8"))
        import re
        for r in cat:
            m = re.search(r"(20\d{2})", str(r.get("date") or ""))
            if not m or int(m.group(1)) not in (2025, 2026):
                continue
            if not r.get("has_html"):
                continue
            cid = r.get("circular_id")
            order.append(f"withdrawn_{cid}" if cid else f"withdrawn_{r.get('section_key','misc')}_{r.get('sr_no','0')}")
    return order


def _load_one(json_path: Path) -> Optional[DocumentRecord]:
    data = json.loads(json_path.read_text(encoding="utf-8"))
    md_rel = data.get("markdown_path")
    md_path = (DATA_DIR.parent / md_rel) if md_rel else None
    if not md_path or not md_path.is_file():
        return None
    return DocumentRecord(
        doc_uid=data["doc_uid"],
        circular_id=data.get("circular_id"),
        lifecycle_status=data.get("lifecycle_status", "ACTIVE"),
        year=data.get("year"),
        metadata=data,
        clean_markdown=md_path.read_text(encoding="utf-8"),
        markdown_path=md_path,
        json_path=json_path,
        images=data.get("images", []) or [],
        tables=data.get("tables", []) or [],
    )


def discover(
    scope: str = "active",
    limit: Optional[int] = 10,
    circular_ids: Optional[List[str]] = None,
    all_docs: bool = False,
) -> List[DocumentRecord]:
    """Returns the ordered list of loadable documents matching the selection."""
    want = set()
    if circular_ids:
        for cid in circular_ids:
            cid = cid.strip()
            if not cid:
                continue
            want.add(cid)
            want.add(f"active_{cid}")
            want.add(f"withdrawn_{cid}")

    ordered: List[str] = _catalog_order(scope)
    if circular_ids:
        ordered = [u for u in ordered if u in want]
        # also allow explicit doc_uids not present in the catalog order
        for u in sorted(want):
            if u not in ordered and any(u.startswith(p) for p in ("active_", "withdrawn_")):
                ordered.append(u)

    records: List[DocumentRecord] = []
    seen: set = set()
    for uid in ordered:
        if uid in seen:
            continue
        seen.add(uid)
        folder = "withdrawn" if uid.startswith("withdrawn_") else "active"
        jp = PROCESSED_JSON_DIR / folder / f"{uid}.json"
        if not jp.is_file():
            continue
        rec = _load_one(jp)
        if rec:
            records.append(rec)

    if circular_ids:
        return records
    if all_docs:
        return records
    return records[: (limit or len(records))]
