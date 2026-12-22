"""
Circular identity validation (read-only).
File: src/retrieval/identity.py

Two identifiers matter:

* ``circular_id``  - the RBI website page id (e.g. 12769). Canonical identity.
* ``circular_number`` / ``rbi_circular_no`` - the RBI reference number.

ACTIVE and WITHDRAWN collections are stored side by side and are never modified
by this module.  We only *classify* a pair so the retrieval layer can state
whether an ACTIVE document is the same circular as its withdrawn twin, or an
anomaly that needs review.

Classification rules
--------------------
same circular_id + normalised reference matches   -> same_circular
same circular_id + reference missing/blank       -> same_circular_unverified
same circular_id + reference mismatch            -> same_id_reference_mismatch
different circular_id + reference matches        -> duplicate_reference_different_id
different circular_id + reference mismatch       -> different
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

# "RBI/2024-2025/101" or "RBI/2024-25/101" grade prefix.
_GRADE_PREFIX = re.compile(
    r"^\s*RBI\s*/\s*\d{4}\s*-\s*(?:\d{4}|\d{2})\s*/\s*\d+\s*", re.IGNORECASE
)
_REF_NO = re.compile(r"\bREF\.?\s*NO\.?\s*", re.IGNORECASE)
_NON_ALNUM = re.compile(r"[^A-Z0-9]+")


def normalize_reference(value: Optional[str]) -> str:
    """Uppercase, strip the RBI grade prefix / 'Ref.No.' and all separators.

    ``RBI/2024-2025/104 Ref.No.DoS.CO.PPG/SEC.13/11.01.005/2024-25`` and
    ``DoS.CO.PPG/SEC.13/11.01.005/2024-25`` both normalise to the same string.
    """
    if not value:
        return ""
    text = str(value).upper()
    text = _REF_NO.sub(" ", text)
    text = _GRADE_PREFIX.sub("", text)
    return _NON_ALNUM.sub("", text)


def references_match(left: Optional[str], right: Optional[str], min_len: int = 8) -> bool:
    """True when the two references are the same circular number.

    Uses containment because the ACTIVE row usually carries the full reference
    (grade prefix + department number) while the WITHDRAWN row carries the
    department number only.  Short references (e.g. "101") are rejected.
    """
    a = normalize_reference(left)
    b = normalize_reference(right)
    if len(a) < min_len or len(b) < min_len:
        return False
    return a in b or b in a


def classify_pair(active: "DocMeta", withdrawn: "DocMeta") -> str:
    same_id = bool(active.circular_id) and active.circular_id == withdrawn.circular_id
    has_refs = bool(
        normalize_reference(active.circular_number)
        and normalize_reference(withdrawn.circular_number)
    )
    match = references_match(active.circular_number, withdrawn.circular_number)

    if same_id:
        if not has_refs:
            return "same_circular_unverified"
        return "same_circular" if match else "same_id_reference_mismatch"
    if match:
        return "duplicate_reference_different_id"
    return "different"


@dataclass
class DocMeta:
    doc_uid: str
    circular_id: Optional[str]
    lifecycle_status: str
    circular_number: Optional[str]
    rbi_circular_no: Optional[str]
    title: Optional[str]
    year: Optional[int]
    department: Optional[str] = None


@dataclass
class IdentityIndex:
    """In-memory snapshot of the (small) document catalogue."""

    docs: List[DocMeta] = field(default_factory=list)
    active: Dict[str, DocMeta] = field(default_factory=dict)          # doc_uid -> meta
    withdrawn: Dict[str, DocMeta] = field(default_factory=dict)       # doc_uid -> meta
    active_by_circular: Dict[str, DocMeta] = field(default_factory=dict)
    withdrawn_by_circular: Dict[str, DocMeta] = field(default_factory=dict)
    active_by_short_ref: Dict[str, DocMeta] = field(default_factory=dict)
    active_by_full_ref: Dict[str, List[DocMeta]] = field(default_factory=dict)
    withdrawn_by_ref: Dict[str, List[DocMeta]] = field(default_factory=dict)

    def validate_active(self, meta: DocMeta) -> Dict[str, Any]:
        """Identity verdict for one ACTIVE document."""
        twin = (
            self.withdrawn_by_circular.get(meta.circular_id)
            if meta.circular_id
            else None
        )
        if twin is None:
            return {
                "has_withdrawn_twin": False,
                "verified": True,
                "classification": "no_withdrawn_twin",
                "twin_doc_uid": None,
                "twin_reference": None,
                "reference_match": None,
            }
        classification = classify_pair(meta, twin)
        return {
            "has_withdrawn_twin": True,
            "verified": classification in ("same_circular", "same_circular_unverified"),
            "classification": classification,
            "twin_doc_uid": twin.doc_uid,
            "twin_reference": twin.circular_number or twin.rbi_circular_no,
            "reference_match": references_match(
                meta.circular_number, twin.circular_number
            ),
        }


def _short_key(value: Optional[str]) -> str:
    return re.sub(r"\s+", "", (value or "").upper())


def load_index(conn) -> IdentityIndex:
    """Loads the catalogue once; ~700 rows, negligible cost."""
    sql = """
        SELECT doc_uid, circular_id, lifecycle_status, circular_number,
               rbi_circular_no, title, year, department
        FROM circulars
        ORDER BY doc_uid
    """
    index = IdentityIndex()
    with conn.cursor() as cur:
        cur.execute(sql)
        for row in cur.fetchall():
            meta = DocMeta(
                doc_uid=row[0],
                circular_id=row[1],
                lifecycle_status=row[2],
                circular_number=row[3],
                rbi_circular_no=row[4],
                title=row[5],
                year=row[6],
                department=row[7],
            )
            index.docs.append(meta)
            if meta.lifecycle_status == "ACTIVE":
                index.active[meta.doc_uid] = meta
                if meta.circular_id:
                    index.active_by_circular[meta.circular_id] = meta
                if meta.rbi_circular_no:
                    index.active_by_short_ref[_short_key(meta.rbi_circular_no)] = meta
                norm = normalize_reference(meta.circular_number)
                if norm:
                    index.active_by_full_ref.setdefault(norm, []).append(meta)
            else:
                index.withdrawn[meta.doc_uid] = meta
                if meta.circular_id:
                    index.withdrawn_by_circular[meta.circular_id] = meta
                norm = normalize_reference(meta.circular_number)
                if norm:
                    index.withdrawn_by_ref.setdefault(norm, []).append(meta)
    return index


def audit(conn) -> Dict[str, Any]:
    """Read-only identity report for every ACTIVE/WITHDRAWN pair."""
    index = load_index(conn)

    pairs: List[Dict[str, Any]] = []
    classification_counts: Dict[str, int] = {}
    for cid, active in sorted(index.active_by_circular.items()):
        twin = index.withdrawn_by_circular.get(cid)
        if twin is None:
            continue
        classification = classify_pair(active, twin)
        classification_counts[classification] = (
            classification_counts.get(classification, 0) + 1
        )
        pairs.append(
            {
                "circular_id": cid,
                "active_doc_uid": active.doc_uid,
                "withdrawn_doc_uid": twin.doc_uid,
                "active_reference": active.circular_number,
                "withdrawn_reference": twin.circular_number,
                "classification": classification,
                "reference_match": references_match(
                    active.circular_number, twin.circular_number
                ),
            }
        )

    # Same normalised reference under two different circular ids (should be 0).
    cross_id: List[Dict[str, Any]] = []
    for norm, actives in index.active_by_full_ref.items():
        for withdrawn in index.withdrawn_by_ref.get(norm, []):
            for active in actives:
                if active.circular_id != withdrawn.circular_id:
                    cross_id.append(
                        {
                            "normalised_reference": norm,
                            "active_doc_uid": active.doc_uid,
                            "active_circular_id": active.circular_id,
                            "withdrawn_doc_uid": withdrawn.doc_uid,
                            "withdrawn_circular_id": withdrawn.circular_id,
                        }
                    )

    # Duplicate references inside the ACTIVE set (worth knowing for citations).
    duplicate_active_refs = [
        {
            "normalised_reference": norm,
            "doc_uids": [m.doc_uid for m in metas],
            "circular_ids": [m.circular_id for m in metas],
        }
        for norm, metas in index.active_by_full_ref.items()
        if len(metas) > 1
    ]

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT COUNT(*)
            FROM circular_chunks c
            JOIN circulars s ON s.doc_uid = c.doc_uid
            WHERE c.lifecycle_status <> s.lifecycle_status
               OR c.circular_id IS DISTINCT FROM s.circular_id
            """
        )
        status_mismatch = int(cur.fetchone()[0])

    null_circular = [m.doc_uid for m in index.docs if not m.circular_id]
    blank_reference = [
        m.doc_uid for m in index.docs if not (m.circular_number or "").strip()
    ]

    return {
        "documents": {
            "total": len(index.docs),
            "active": len(index.active),
            "withdrawn": len(index.withdrawn),
        },
        "same_circular_id_pairs": len(pairs),
        "classification_counts": classification_counts,
        "pairs": pairs,
        "cross_id_reference_matches": cross_id,
        "duplicate_active_references": duplicate_active_refs,
        "null_circular_id_docs": null_circular,
        "blank_reference_docs": blank_reference,
        "chunk_status_mismatches": status_mismatch,
        "ok": (
            not cross_id
            and status_mismatch == 0
            and all(p["classification"] == "same_circular" for p in pairs)
        ),
    }


def audit_to_markdown(report: Dict[str, Any]) -> str:
    docs = report["documents"]
    lines = [
        "# Circular identity validation (read-only)",
        "",
        f"- Documents: **{docs['total']}** "
        f"(ACTIVE {docs['active']}, WITHDRAWN {docs['withdrawn']})",
        f"- ACTIVE/WITHDRAWN pairs sharing a `circular_id`: "
        f"**{report['same_circular_id_pairs']}**",
        f"- Cross-id reference matches: "
        f"**{len(report['cross_id_reference_matches'])}**",
        f"- Chunk/document status mismatches: "
        f"**{report['chunk_status_mismatches']}**",
        f"- Overall identity check: **{'PASS' if report['ok'] else 'REVIEW'}**",
        "",
        "## Pair classification",
        "",
        "| Classification | Pairs |",
        "| :--- | ---: |",
    ]
    for name, count in sorted(report["classification_counts"].items()):
        lines.append(f"| `{name}` | {count} |")

    anomalies = [
        p for p in report["pairs"] if p["classification"] != "same_circular"
    ]
    if anomalies:
        lines += [
            "",
            "## Pairs needing review",
            "",
            "| circular_id | ACTIVE | WITHDRAWN | Classification |",
            "| :--- | :--- | :--- | :--- |",
        ]
        for p in anomalies[:50]:
            lines.append(
                f"| {p['circular_id']} | {p['active_doc_uid']} | "
                f"{p['withdrawn_doc_uid']} | `{p['classification']}` |"
            )

    if report["null_circular_id_docs"]:
        lines += [
            "",
            "## Documents without a circular_id",
            "",
            *[f"- `{d}`" for d in report["null_circular_id_docs"]],
        ]

    lines += [
        "",
        "> No rows were modified. Both collections are left exactly as stored.",
        "",
    ]
    return "\n".join(lines)
