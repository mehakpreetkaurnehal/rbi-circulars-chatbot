"""
Retrieval pipeline: hybrid candidate generation -> RRF -> local rerank ->
ACTIVE-only, identity-checked evidence.
File: src/retrieval/pipeline.py

Read-only.  No API keys: the query is embedded with the same local BGE-M3 model
used for the corpus and reranked by a local BGE cross-encoder.
"""

from __future__ import annotations

import logging
import time
from collections import Counter
from typing import Any, Dict, List, Optional, Sequence

from src.pipeline import db
from src.pipeline.config import EMBED
from src.pipeline.embeddings import LocalBackend

from .config import SEARCH_SCOPE, RetrievalConfig
from .identity import IdentityIndex, load_index
from .reranker import LocalReranker
from .search import (
    extract_query_keys,
    fetch_doc_chunks,
    fts_search,
    load_lexeme_df,
    strip_front_matter,
    structured_lookup,
    vector_search,
)

log = logging.getLogger("retrieval.pipeline")


class RetrievalEngine:
    """One instance per process; reuse it for every question."""

    def __init__(self, cfg: Optional[RetrievalConfig] = None):
        self.cfg = cfg or RetrievalConfig()
        self.conn = db.connect()
        self.index: IdentityIndex = load_index(self.conn)
        self.lexeme_df, self.active_chunk_count = load_lexeme_df(self.conn)
        self.embedder = LocalBackend(EMBED)
        self.reranker = (
            LocalReranker(self.cfg) if self.cfg.rerank_enabled else None
        )
        self._stored_revisions: set = set()
        self._revision_checked = False
        self._check_stored_provenance()

    # ------------------------------------------------------------------ #
    # Setup / safety checks
    # ------------------------------------------------------------------ #
    def _check_stored_provenance(self) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                """
                SELECT DISTINCT embedding_model, embedding_revision, embedding_dim
                FROM circular_chunks
                WHERE embedding IS NOT NULL
                """
            )
            rows = cur.fetchall()
        if not rows:
            raise RuntimeError(
                "No embedded chunks found. Run the storage pipeline before retrieval."
            )
        for model, revision, dim in rows:
            if model != EMBED.model or int(dim or 0) != EMBED.dim:
                raise RuntimeError(
                    "Embedding provenance mismatch: database has "
                    f"{model}/{dim}-d but retrieval is configured for "
                    f"{EMBED.model}/{EMBED.dim}-d. Re-embed or fix EMBEDDING_MODEL."
                )
            if revision:
                self._stored_revisions.add(revision)

    def _check_loaded_revision(self) -> None:
        if self._revision_checked:
            return
        concrete_stored = {
            r for r in self._stored_revisions if r and r != "unresolved"
        }
        revision = getattr(self.embedder, "revision", "unresolved")
        if (
            concrete_stored
            and revision
            and revision != "unresolved"
            and revision not in concrete_stored
        ):
            raise RuntimeError(
                "Query embedder revision "
                f"{revision} does not match stored revision(s) {sorted(concrete_stored)}. "
                "Refusing to mix vector spaces."
            )
        self._revision_checked = True

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ #
    # Main entry point
    # ------------------------------------------------------------------ #
    def retrieve(
        self,
        question: str,
        final_k: Optional[int] = None,
        rerank: Optional[bool] = None,
    ) -> Dict[str, Any]:
        question = (question or "").strip()
        if not question:
            raise ValueError("Question is empty.")

        final_k = max(1, int(final_k or self.cfg.final_k))
        use_rerank = (self.reranker is not None) and (
            True if rerank is None else bool(rerank)
        )

        warnings: List[str] = []
        t_start = time.perf_counter()

        # 1) Query embedding (local BGE-M3).
        t0 = time.perf_counter()
        query_vector = self.embedder.encode([question])[0]
        self._check_loaded_revision()
        embed_ms = (time.perf_counter() - t0) * 1000

        # 2) Candidate generation (all branches ACTIVE-only).
        t0 = time.perf_counter()
        keys = extract_query_keys(question)
        vector_hits = vector_search(self.conn, query_vector, k=self.cfg.vector_k)
        fts_hits = fts_search(
            self.conn,
            question,
            k=self.cfg.fts_k,
            lexeme_df=self.lexeme_df,
            total_chunks=self.active_chunk_count,
        )
        structured_docs = structured_lookup(keys, self.index)
        candidates = self._fuse(vector_hits, fts_hits, structured_docs)
        search_ms = (time.perf_counter() - t0) * 1000

        if not candidates:
            warnings.append("no_candidates: nothing in the ACTIVE corpus matched.")
        if keys["circular_ids"] or keys["references"]:
            if not structured_docs:
                warnings.append(
                    "quoted_reference_not_found: the id/reference in the question "
                    "does not match any ACTIVE circular."
                )

        # 3) Local reranking.
        t0 = time.perf_counter()
        ranked = self._rerank(question, candidates, use_rerank)
        rerank_ms = (time.perf_counter() - t0) * 1000

        # 4) Final selection + identity validation.
        selected = self._select(ranked, final_k)
        if use_rerank:
            # Keep chunks that clear the provisional relevance gate.  An exact
            # quoted circular_id / reference match is authoritative, so it is
            # kept even when the cross-encoder scores the body text low.
            selected = [
                hit
                for hit in selected
                if hit.get("structured")
                or float(hit.get("rerank") or 0.0) >= self.cfg.min_rerank_score
            ]
        evidence = [self._to_evidence(hit) for hit in selected]

        for item in evidence:
            ident = item["identity"]
            if not ident["verified"]:
                warnings.append(
                    "identity_mismatch: "
                    f"circular_id={item['circular_id']} classified as "
                    f"{ident['classification']} against {ident['twin_doc_uid']}."
                )

        top_score = self._top_score(selected, use_rerank)
        found = self._is_found(selected, top_score, use_rerank)
        strength = (
            "strong"
            if found and top_score >= self.cfg.strong_rerank_score
            else "moderate"
            if found
            else "weak"
        )

        return {
            "query": question,
            "scope": SEARCH_SCOPE,
            "found": found,
            "confidence": round(float(top_score), 4),
            "strength": strength,
            "evidence": evidence,
            "warnings": list(dict.fromkeys(warnings)),
            "keys": keys,
            "stats": {
                "vector_hits": len(vector_hits),
                "fts_hits": len(fts_hits),
                "structured_docs": len(structured_docs),
                "candidates": len(candidates),
                "reranked": min(len(candidates), self.cfg.rerank_candidates)
                if use_rerank
                else 0,
                "selected": len(selected),
                "rerank_enabled": use_rerank,
                "latency_ms": {
                    "embed": round(embed_ms, 1),
                    "search": round(search_ms, 1),
                    "rerank": round(rerank_ms, 1),
                    "total": round((time.perf_counter() - t_start) * 1000, 1),
                },
            },
        }

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #
    def _fuse(
        self,
        vector_hits: Sequence[Dict[str, Any]],
        fts_hits: Sequence[Dict[str, Any]],
        structured_docs: Sequence[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """Reciprocal Rank Fusion + structured-document boost."""
        k = max(1, self.cfg.rrf_k)
        fused: Dict[str, Dict[str, Any]] = {}

        def merge(hit: Dict[str, Any], rank: int, source: str) -> None:
            item = fused.get(hit["chunk_id"])
            if item is None:
                item = dict(hit)
                item.update(
                    vector_rank=None,
                    fts_rank=None,
                    vector_score=None,
                    fts_score=None,
                    rrf=0.0,
                    structured=False,
                )
                fused[hit["chunk_id"]] = item
            item[f"{source}_rank"] = rank
            item[f"{source}_score"] = hit["score"]
            item["rrf"] += 1.0 / (k + rank)

        for rank, hit in enumerate(vector_hits, start=1):
            merge(hit, rank, "vector")
        for rank, hit in enumerate(fts_hits, start=1):
            merge(hit, rank, "fts")

        if structured_docs:
            doc_uids = {doc["doc_uid"] for doc in structured_docs}
            boost = self.cfg.structured_boost / (k + 1)
            for item in fused.values():
                if item["doc_uid"] in doc_uids:
                    item["rrf"] += boost
                    item["structured"] = True

            present = {item["doc_uid"] for item in fused.values()}
            top_rrf = max((item["rrf"] for item in fused.values()), default=0.0)
            for doc in structured_docs:
                if doc["doc_uid"] in present:
                    continue
                for hit in fetch_doc_chunks(self.conn, doc["doc_uid"], limit=2):
                    item = dict(hit)
                    item.update(
                        vector_rank=None,
                        fts_rank=None,
                        vector_score=None,
                        fts_score=None,
                        rrf=top_rrf + boost,
                        structured=True,
                    )
                    fused.setdefault(hit["chunk_id"], item)
                    present.add(doc["doc_uid"])

        return sorted(fused.values(), key=lambda x: x["rrf"], reverse=True)

    def _rerank(
        self, question: str, candidates: Sequence[Dict[str, Any]], use_rerank: bool
    ) -> List[Dict[str, Any]]:
        # Diversify before reranking so one verbose circular cannot fill the pool.
        # Exact id/reference matches enter the pool first.
        ordered = [c for c in candidates if c.get("structured")] + [
            c for c in candidates if not c.get("structured")
        ]
        ranked: List[Dict[str, Any]] = []
        cap = max(1, self.cfg.candidate_max_per_circular)
        counts: Counter = Counter()
        for item in ordered:
            key = item.get("circular_id") or item.get("doc_uid")
            if counts[key] >= cap:
                continue
            ranked.append(item)
            counts[key] += 1
            if len(ranked) >= self.cfg.rerank_candidates:
                break
        if not use_rerank or self.reranker is None:
            for item in ranked:
                item["rerank"] = None
            return ranked

        texts: List[str] = []
        max_chars = max(200, int(self.cfg.rerank_max_chars or 0))
        for item in ranked:
            body = strip_front_matter(item["chunk_text"])
            title = (item.get("title") or "").strip()
            heading = (item.get("section_heading") or "").strip()
            prefix_parts: List[str] = []
            if title:
                prefix_parts.append(title)
            if heading and heading != title:
                prefix_parts.append(heading)
            prefix = "\n".join(prefix_parts)
            if prefix:
                room = max(200, max_chars - len(prefix) - 2)
                text = f"{prefix}\n\n{body[:room]}"
            else:
                text = body[:max_chars]
            texts.append(text[:max_chars])

        scores = self.reranker.score(question, texts)
        for item, score in zip(ranked, scores):
            item["rerank"] = score
        ranked.sort(key=lambda x: x["rerank"], reverse=True)
        # Exact id/reference matches lead the evidence list regardless of the
        # cross-encoder score (the body rarely repeats its own circular id).
        return [x for x in ranked if x.get("structured")] + [
            x for x in ranked if not x.get("structured")
        ]

    def _select(
        self, ranked: Sequence[Dict[str, Any]], final_k: int
    ) -> List[Dict[str, Any]]:
        selected: List[Dict[str, Any]] = []
        per_circular: Counter = Counter()
        seen_hashes: set = set()

        for item in ranked:
            key = item.get("circular_id") or item.get("doc_uid")
            if per_circular[key] >= self.cfg.max_per_circular:
                continue
            if item["content_sha256"] in seen_hashes:
                continue
            if self.cfg.avoid_adjacent_chunks and any(
                prev["doc_uid"] == item["doc_uid"]
                and abs((prev.get("chunk_index") or 0) - (item.get("chunk_index") or 0)) <= 1
                for prev in selected
            ):
                continue

            selected.append(item)
            per_circular[key] += 1
            seen_hashes.add(item["content_sha256"])
            if len(selected) >= final_k:
                break

        return selected

    def _to_evidence(self, hit: Dict[str, Any]) -> Dict[str, Any]:
        meta = self.index.active.get(hit["doc_uid"])
        identity = (
            self.index.validate_active(meta)
            if meta is not None
            else {
                "has_withdrawn_twin": False,
                "verified": False,
                "classification": "not_in_active_index",
                "twin_doc_uid": None,
                "twin_reference": None,
                "reference_match": None,
            }
        )
        return {
            "chunk_id": hit["chunk_id"],
            "doc_uid": hit["doc_uid"],
            "circular_id": hit["circular_id"],
            "circular_number": hit["circular_number"],
            "rbi_circular_no": hit["rbi_circular_no"],
            "title": hit["title"],
            "year": hit["year"],
            "issue_date": hit.get("issue_date"),
            "department": hit["department"],
            "section_heading": hit["section_heading"],
            "chunk_type": hit["chunk_type"],
            "chunk_index": hit["chunk_index"],
            "token_count": hit["token_count"],
            "text": strip_front_matter(hit["chunk_text"]),
            "scores": {
                "vector": _round(hit.get("vector_score")),
                "fts": _round(hit.get("fts_score")),
                "rrf": _round(hit.get("rrf")),
                "rerank": _round(hit.get("rerank")),
            },
            "identity": identity,
        }

    def _top_score(
        self, selected: Sequence[Dict[str, Any]], use_rerank: bool
    ) -> float:
        if not selected:
            return 0.0
        if use_rerank:
            return max(float(item.get("rerank") or 0.0) for item in selected)
        return max(float(item.get("vector_score") or 0.0) for item in selected)

    def _is_found(
        self, selected: Sequence[Dict[str, Any]], top_score: float, use_rerank: bool
    ) -> bool:
        if not selected:
            return False
        if use_rerank:
            return top_score >= self.cfg.min_rerank_score or any(
                item.get("structured") for item in selected
            )
        # Without a reranker, accept a structured hit even if vector scores are low.
        if any(item.get("structured") for item in selected):
            return True
        return top_score >= self.cfg.min_vector_score


def _round(value: Optional[float], digits: int = 4) -> Optional[float]:
    if value is None:
        return None
    return round(float(value), digits)


def format_context(result: Dict[str, Any]) -> str:
    """Ready-to-use evidence block for a future answer layer."""
    blocks: List[str] = []
    for number, item in enumerate(result.get("evidence", []), start=1):
        reference = item.get("rbi_circular_no") or item.get("circular_number") or "-"
        blocks.append(
            f"[{number}] circular_id={item['circular_id']} | reference={reference} | "
            f"title={item['title']} | section={item['section_heading']} | "
            f"chunk={item['chunk_id']}\n{item['text']}"
        )
    return "\n\n".join(blocks)
