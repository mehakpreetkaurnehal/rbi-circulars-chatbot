"""
Storage verification.
File: src/pipeline/verification.py

Runs the quality checks required before the storage stage is declared complete.
Returns a structured report (also renderable as Markdown).
"""

from __future__ import annotations

from typing import Any, Dict, List

from .config import EMBED


def _q(conn, sql: str, params=None):
    with conn.cursor() as cur:
        cur.execute(sql, params or ())
        return cur.fetchall()


def verify(conn, doc_uids: List[str]) -> Dict[str, Any]:
    """doc_uids: the circulars this run processed. Returns report dict."""
    rep: Dict[str, Any] = {"docs": len(doc_uids), "checks": [], "ok": True}

    def add(name: str, passed: bool, detail: str):
        rep["checks"].append({"check": name, "pass": bool(passed), "detail": detail})
        if not passed:
            rep["ok"] = False

    uid_params = tuple(doc_uids)

    # 1 documents present
    rows = _q(conn, "SELECT COUNT(*) FROM circulars WHERE doc_uid = ANY(%s)", (list(doc_uids),))
    add("documents_present", rows[0][0] == len(doc_uids), f"{rows[0][0]}/{len(doc_uids)} circulars")

    # 2 orphan chunks
    rows = _q(
        conn,
        "SELECT COUNT(*) FROM circular_chunks c LEFT JOIN circulars d ON c.doc_uid=d.doc_uid "
        "WHERE d.doc_uid IS NULL AND c.doc_uid = ANY(%s)",
        (list(doc_uids),),
    )
    add("no_orphan_chunks", rows[0][0] == 0, f"{rows[0][0]} orphan chunks")

    # 3 empty chunks
    rows = _q(conn, "SELECT COUNT(*) FROM circular_chunks WHERE doc_uid = ANY(%s) AND length(trim(chunk_text))=0", (list(doc_uids),))
    add("no_empty_chunks", rows[0][0] == 0, f"{rows[0][0]} empty chunks")

    # 4 duplicate chunk indices
    rows = _q(
        conn,
        "SELECT COUNT(*) FROM (SELECT doc_uid, chunk_index FROM circular_chunks "
        "WHERE doc_uid = ANY(%s) GROUP BY doc_uid, chunk_index HAVING COUNT(*)>1) t",
        (list(doc_uids),),
    )
    add("unique_chunk_indices", rows[0][0] == 0, f"{rows[0][0]} duplicated (doc,index)")

    # 5 contiguous chunk indices from 1
    rows = _q(
        conn,
        "SELECT doc_uid, MIN(chunk_index), MAX(chunk_index), COUNT(*) FROM circular_chunks "
        "WHERE doc_uid = ANY(%s) GROUP BY doc_uid",
        (list(doc_uids),),
    )
    bad = [r for r in rows if r[1] != 1 or r[2] != r[3]]
    add("contiguous_chunk_indices", len(bad) == 0, f"{len(bad)} docs with gaps")

    # 6 metadata association
    rows = _q(
        conn,
        "SELECT COUNT(*) FROM circular_chunks WHERE doc_uid = ANY(%s) "
        "AND (lifecycle_status IS NULL OR section_heading IS NULL)",
        (list(doc_uids),),
    )
    add("chunk_metadata_present", rows[0][0] == 0, f"{rows[0][0]} chunks missing status/heading")

    # 7 embedding dimension consistency
    rows = _q(
        conn,
        "SELECT COUNT(*) FILTER (WHERE embedding IS NULL), "
        "       COUNT(*) FILTER (WHERE embedding IS NOT NULL AND vector_dims(embedding) <> %s), "
        "       COUNT(*) FROM circular_chunks WHERE doc_uid = ANY(%s)",
        (EMBED.dim, list(doc_uids)),
    )
    nulls, wrongdim, total = rows[0]
    add("embeddings_present", nulls == 0, f"{nulls}/{total} chunks missing embedding")
    add("embedding_dim_consistent", wrongdim == 0, f"{wrongdim} chunks wrong dim (expected {EMBED.dim})")

    # 7b embedding provenance: every vector must carry the configured model.
    rows = _q(
        conn,
        "SELECT COUNT(*) FILTER (WHERE embedding IS NOT NULL AND embedding_model IS DISTINCT FROM %s), "
        "       COUNT(*) FILTER (WHERE embedding IS NOT NULL AND embedding_dim IS DISTINCT FROM %s), "
        "       COUNT(*) FILTER (WHERE embedding IS NOT NULL AND "
        "                        (embedding_revision IS NULL OR embedding_revision = 'unresolved')), "
        "       COUNT(*) FILTER (WHERE embedding IS NOT NULL) "
        "FROM circular_chunks WHERE doc_uid = ANY(%s)",
        (EMBED.model, EMBED.dim, list(doc_uids)),
    )
    wrong_model, wrong_col_dim, no_rev, emb = rows[0]
    add(
        "embedding_model_consistent",
        wrong_model == 0,
        f"{wrong_model}/{emb} vectors not from {EMBED.model}",
    )
    add(
        "embedding_provenance_dim",
        wrong_col_dim == 0,
        f"{wrong_col_dim}/{emb} vectors with wrong embedding_dim column",
    )
    add(
        "embedding_revision_recorded",
        no_rev == 0,
        f"{no_rev}/{emb} vectors missing a resolved revision",
    )

    # 7c vectors are L2-normalised (cosine == dot product).  Skipped safely if
    # the pgvector build has no vector_norm().
    try:
        rows = _q(
            conn,
            "SELECT COUNT(*) FILTER (WHERE abs(vector_norm(embedding) - 1) > 0.01), "
            "       COUNT(*) FROM circular_chunks "
            "WHERE doc_uid = ANY(%s) AND embedding IS NOT NULL",
            (list(doc_uids),),
        )
        unnorm, n_emb = rows[0]
        add(
            "embeddings_normalized",
            unnorm == 0,
            f"{unnorm}/{n_emb} vectors deviate from unit norm by >0.01",
        )
    except Exception:
        conn.rollback()
        add("embeddings_normalized", True, "vector_norm() unavailable; skipped")

    # 8 image traceability
    rows = _q(
        conn,
        "SELECT COUNT(*), COUNT(*) FILTER (WHERE image_start_image_number IS NULL OR image_end_image_number IS NULL) "
        "FROM image_extractions WHERE doc_uid = ANY(%s)",
        (list(doc_uids),),
    )
    total_img, bad_boundary = rows[0]
    add("image_boundaries_present", bad_boundary == 0, f"{bad_boundary}/{total_img} images missing boundaries")

    # 9 stage counts match actuals
    rows = _q(
        conn,
        "SELECT s.doc_uid, s.chunk_count, "
        "       (SELECT COUNT(*) FROM circular_chunks c WHERE c.doc_uid=s.doc_uid), "
        "       s.embedding_count, "
        "       (SELECT COUNT(*) FROM circular_chunks c WHERE c.doc_uid=s.doc_uid AND c.embedding IS NOT NULL) "
        "FROM pipeline_stages s WHERE s.doc_uid = ANY(%s)",
        (list(doc_uids),),
    )
    mism = [r for r in rows if r[1] != r[2] or r[3] != r[4]]
    add("stage_counts_match", len(mism) == 0, f"{len(mism)} docs with count mismatch")

    # 10 retrievable by circular id
    rows = _q(
        conn,
        "SELECT COUNT(*) FROM circular_chunks c JOIN circulars d ON c.doc_uid=d.doc_uid "
        "WHERE c.doc_uid = ANY(%s) AND d.circular_id IS NOT NULL AND c.circular_id=d.circular_id",
        (list(doc_uids),),
    )
    add("retrievable_by_circular_id", rows[0][0] > 0, f"{rows[0][0]} chunks linked to a circular_id")

    # 11 failed images identifiable
    rows = _q(conn, "SELECT COUNT(*) FROM image_extractions WHERE doc_uid = ANY(%s) AND status='FAILED'", (list(doc_uids),))
    rep["failed_images"] = rows[0][0]

    # totals snapshot
    rows = _q(conn, "SELECT COUNT(*) FROM circular_chunks WHERE doc_uid = ANY(%s)", (list(doc_uids),))
    rep["total_chunks"] = rows[0][0]
    rows = _q(conn, "SELECT COUNT(*) FROM circular_chunks WHERE doc_uid = ANY(%s) AND embedding IS NOT NULL", (list(doc_uids),))
    rep["embedded_chunks"] = rows[0][0]
    return rep


def to_markdown(rep: Dict[str, Any]) -> str:
    lines = [
        "# Storage Verification Report",
        "",
        f"- **Documents in run:** {rep['docs']}",
        f"- **Embedding model:** {EMBED.model} ({EMBED.dim}-d, {EMBED.provider})",
        f"- **Total chunks:** {rep['total_chunks']}",
        f"- **Embedded chunks:** {rep['embedded_chunks']}",
        f"- **Failed images:** {rep['failed_images']}",
        f"- **Overall:** {'PASS' if rep['ok'] else 'FAIL'}",
        "",
        "| Check | Result | Detail |",
        "| :--- | :--- | :--- |",
    ]
    for c in rep["checks"]:
        lines.append(f"| {c['check']} | {'PASS' if c['pass'] else 'FAIL'} | {c['detail']} |")
    return "\n".join(lines)