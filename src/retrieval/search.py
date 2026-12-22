"""
Search primitives (read-only SQL).
File: src/retrieval/search.py

Three candidate generators, all restricted to ACTIVE circulars:

* ``vector_search``     - pgvector cosine similarity over BGE-M3 embeddings,
* ``fts_search``        - PostgreSQL full-text search (generated ``tsv`` + GIN),
* ``structured_lookup`` - deterministic lookup when the question quotes a
  circular id or an RBI reference number.

No SQL here writes to the database.
"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.pipeline.config import EMBED
from src.pipeline.db import vector_literal

from .identity import DocMeta, IdentityIndex, normalize_reference

# Columns returned by every search (metadata comes from ``circulars``).
_COLUMNS = """
    c.chunk_id, c.doc_uid, c.circular_id, c.chunk_index, c.section_heading,
    c.chunk_type, c.token_count, c.chunk_text, c.content_sha256,
    s.title, s.circular_number, s.rbi_circular_no, s.department, s.year,
    s.issue_date
"""

_SCOPE_SQL = """
    s.lifecycle_status = 'ACTIVE'
    AND c.lifecycle_status = 'ACTIVE'
"""


def strip_front_matter(text: str) -> str:
    """Removes the YAML header that chunk_text carries for self-description."""
    if text.startswith("---"):
        end = text.find("---", 3)
        if end != -1:
            return text[end + 3 :].lstrip("\n")
    return text


def _hit(row: Sequence[Any], score: float) -> Dict[str, Any]:
    return {
        "chunk_id": row[0],
        "doc_uid": row[1],
        "circular_id": row[2],
        "chunk_index": row[3],
        "section_heading": row[4],
        "chunk_type": row[5],
        "token_count": row[6],
        "chunk_text": row[7],
        "content_sha256": row[8],
        "title": row[9],
        "circular_number": row[10],
        "rbi_circular_no": row[11],
        "department": row[12],
        "year": row[13],
        "issue_date": row[14],
        "score": float(score or 0.0),
    }


def vector_search(
    conn,
    query_vector: Sequence[float],
    k: int = 50,
    model: Optional[str] = None,
    dim: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Top-k dense candidates (cosine similarity, ACTIVE only)."""
    model = model or EMBED.model
    dim = dim or EMBED.dim
    vec = vector_literal(query_vector)
    sql = f"""
        SELECT {_COLUMNS},
               1 - (c.embedding <=> %s::vector) AS score
        FROM circular_chunks c
        JOIN circulars s ON s.doc_uid = c.doc_uid
        WHERE {_SCOPE_SQL}
          AND c.embedding IS NOT NULL
          AND c.embedding_model = %s
          AND c.embedding_dim = %s
        ORDER BY c.embedding <=> %s::vector
        LIMIT %s
    """
    with conn.cursor() as cur:
        cur.execute(sql, (vec, model, dim, vec, max(1, k)))
        return [_hit(row[:-1], row[-1]) for row in cur.fetchall()]


_ACTIVE_TSV_SQL = (
    "SELECT tsv FROM circular_chunks "
    "WHERE lifecycle_status = 'ACTIVE' AND tsv IS NOT NULL"
)


def load_lexeme_df(conn) -> Tuple[Dict[str, int], int]:
    """Document frequency of every active lexeme (for IDF term weighting).

    Runs once per engine start (~2 s).  PostgreSQL's rank functions do not use
    IDF, so a common phrase like "scheduled commercial banks" would otherwise
    drown a rare key term like "LCR".
    """
    with conn.cursor() as cur:
        cur.execute("SELECT word, ndoc FROM ts_stat(%s)", (_ACTIVE_TSV_SQL,))
        stats = {word: int(ndoc) for word, ndoc in cur.fetchall()}
        cur.execute(
            "SELECT COUNT(*) FROM circular_chunks "
            "WHERE lifecycle_status = 'ACTIVE' AND tsv IS NOT NULL"
        )
        total = int(cur.fetchone()[0])
    return stats, total


def _tsquery_or(lexemes: Sequence[str]) -> str:
    return " | ".join("'" + lexeme.replace("'", "''") + "'" for lexeme in lexemes)


def fts_search(
    conn,
    question: str,
    k: int = 50,
    lexeme_df: Optional[Dict[str, int]] = None,
    total_chunks: int = 0,
) -> List[Dict[str, Any]]:
    """Top-k lexical candidates via the generated ``tsv`` column (ACTIVE only).

    PostgreSQL's ``ts_rank_cd`` has no IDF and long boilerplate chunks can
    outrank the right paragraph.  We therefore:

    1. stem the question into lexemes;
    2. prefer *distinctive* terms (document frequency <= 15% of active chunks)
       when any exist - e.g. "lcr" instead of "bank";
    3. fetch the matching chunks through the GIN index;
    4. score them by IDF-weighted coverage of the question terms.

    The 15% distinctiveness threshold keeps common phrase questions working:
    if every term is common, all terms are used.
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT tsvector_to_array(to_tsvector('english', %s))", (question,)
        )
        row = cur.fetchone()
    lexemes = sorted(set(row[0] or [])) if row else []
    if not lexemes:
        return []

    if lexeme_df and total_chunks > 0:
        max_df = max(50, int(0.15 * total_chunks))
        idf: Dict[str, float] = {}
        for lexeme in lexemes:
            df = lexeme_df.get(lexeme, 0)
            idf[lexeme] = math.log((total_chunks - df + 0.5) / (df + 0.5) + 1.0)
        distinctive = [l for l in lexemes if lexeme_df.get(l, 0) <= max_df]
        terms = distinctive or lexemes
    else:
        idf = {lexeme: 1.0 for lexeme in lexemes}
        terms = lexemes

    tsq_text = _tsquery_or(terms)
    if not tsq_text:
        return []
    pool = max(200, k * 4)

    sql = f"""
        SELECT {_COLUMNS},
               ts_rank_cd(c.tsv, to_tsquery('english', %s), 0) AS rank_cd,
               tsvector_to_array(c.tsv) AS lexemes
        FROM circular_chunks c
        JOIN circulars s ON s.doc_uid = c.doc_uid
        WHERE {_SCOPE_SQL}
          AND c.tsv @@ to_tsquery('english', %s)
        ORDER BY rank_cd DESC, c.chunk_id
        LIMIT %s
    """
    hits: List[Dict[str, Any]] = []
    with conn.cursor() as cur:
        cur.execute(sql, (tsq_text, tsq_text, pool))
        for row in cur.fetchall():
            chunk_lexemes = set(row[-1] or [])
            weight = sum(idf[term] for term in terms if term in chunk_lexemes)
            if weight <= 0:
                continue
            hit = _hit(row[:-2], weight)
            hit["_rank_cd"] = float(row[-2] or 0.0)
            hits.append(hit)

    hits.sort(key=lambda h: (-h["score"], -h["_rank_cd"], h["chunk_id"]))
    for hit in hits:
        hit.pop("_rank_cd", None)
    return hits[: max(1, k)]


# --------------------------------------------------------------------------- #
# Structured lookup (circular id / RBI reference quoted in the question)
# --------------------------------------------------------------------------- #
_CID_PATTERNS = (
    re.compile(r"\bcircular\s*(?:id|no\.?|number)?\s*[:#=]?\s*(\d{4,6})\b", re.I),
    re.compile(r"\bId\s*=\s*(\d{4,6})\b", re.I),
    re.compile(r"\bid\s*[:=]\s*(\d{4,6})\b", re.I),
)
_RBI_REF = re.compile(r"RBI\s*/\s*\d{4}\s*-\s*(?:\d{4}|\d{2})\s*/\s*\d+", re.I)
_REF_NO = re.compile(
    r"Ref\.?\s*No\.?\s*([A-Za-z0-9][A-Za-z0-9()./\- ]{5,80})", re.I
)


def _short_key(value: Optional[str]) -> str:
    return re.sub(r"\s+", "", (value or "").upper())


def extract_query_keys(question: str) -> Dict[str, List[str]]:
    """Finds circular ids and reference numbers explicitly quoted by the user."""
    ids: List[str] = []
    for pattern in _CID_PATTERNS:
        ids.extend(m.group(1) for m in pattern.finditer(question))

    refs: List[str] = [m.group(0) for m in _RBI_REF.finditer(question)]
    for match in _REF_NO.finditer(question):
        refs.append(match.group(1).strip(" .,;"))

    # Stable de-duplication.
    return {
        "circular_ids": list(dict.fromkeys(ids)),
        "references": list(dict.fromkeys(refs)),
    }


def structured_lookup(
    keys: Dict[str, List[str]], index: IdentityIndex
) -> List[Dict[str, Any]]:
    """Resolves quoted ids/references to ACTIVE documents (no DB round-trip)."""
    matches: Dict[str, Dict[str, Any]] = {}

    def add(meta: DocMeta, match_type: str, matched: str) -> None:
        if meta.doc_uid in matches:
            return
        matches[meta.doc_uid] = {
            "doc_uid": meta.doc_uid,
            "circular_id": meta.circular_id,
            "title": meta.title,
            "match_type": match_type,
            "matched": matched,
        }

    for cid in keys.get("circular_ids", []):
        meta = index.active_by_circular.get(cid)
        if meta:
            add(meta, "circular_id", cid)

    for ref in keys.get("references", []):
        meta = index.active_by_short_ref.get(_short_key(ref))
        if meta:
            add(meta, "rbi_circular_no", ref)
            continue
        norm = normalize_reference(ref)
        if len(norm) < 8:
            continue
        for full_norm, metas in index.active_by_full_ref.items():
            if norm in full_norm or full_norm in norm:
                for candidate in metas:
                    add(candidate, "reference", ref)
                break

    return list(matches.values())


def fetch_doc_chunks(conn, doc_uid: str, limit: int = 2) -> List[Dict[str, Any]]:
    """First chunks of a specific ACTIVE document (used by structured lookup)."""
    sql = f"""
        SELECT {_COLUMNS}, 0.0 AS score
        FROM circular_chunks c
        JOIN circulars s ON s.doc_uid = c.doc_uid
        WHERE c.doc_uid = %s AND {_SCOPE_SQL}
        ORDER BY c.chunk_index
        LIMIT %s
    """
    with conn.cursor() as cur:
        cur.execute(sql, (doc_uid, max(1, limit)))
        return [_hit(row[:-1], row[-1]) for row in cur.fetchall()]
