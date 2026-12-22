"""
Retrieval configuration.
File: src/retrieval/config.py

Every knob is overridable from ``.env`` / the environment, but the defaults are
the ones agreed in ``docs/RETRIEVAL_RULES.md``:

* search scope is ALWAYS ACTIVE circulars (withdrawn content is never returned),
* hybrid retrieval = dense vectors + PostgreSQL full-text, fused with RRF,
* optional local cross-encoder reranker (BGE reranker, CPU, no API key),
* at most two chunks per circular in the final evidence set.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from src.pipeline.config import PROJECT_ROOT  # noqa: F401  (loads .env)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off")


# Hard rule: the chatbot answers from current RBI circulars only.
SEARCH_SCOPE = "ACTIVE"


@dataclass(frozen=True)
class RetrievalConfig:
    # ---- candidate generation ------------------------------------------- #
    vector_k: int = _env_int("RETRIEVAL_VECTOR_K", 50)
    fts_k: int = _env_int("RETRIEVAL_FTS_K", 50)
    rrf_k: int = _env_int("RETRIEVAL_RRF_K", 60)
    structured_boost: float = _env_float("RETRIEVAL_STRUCTURED_BOOST", 1.0)

    # ---- reranking ------------------------------------------------------- #
    rerank_enabled: bool = _env_bool("RETRIEVAL_RERANK", True)
    rerank_model: str = os.getenv("RETRIEVAL_RERANK_MODEL", "BAAI/bge-reranker-base")
    rerank_device: str = os.getenv("RETRIEVAL_RERANK_DEVICE", "cpu")
    rerank_batch_size: int = _env_int("RETRIEVAL_RERANK_BATCH", 8)
    # Never reach out to the network for the reranker; use the local cache.
    rerank_local_only: bool = _env_bool("RETRIEVAL_RERANK_LOCAL_ONLY", True)
    rerank_candidates: int = _env_int("RETRIEVAL_RERANK_CANDIDATES", 12)
    # Prefix of each chunk shown to the reranker (speed on CPU).
    rerank_max_chars: int = _env_int("RETRIEVAL_RERANK_MAX_CHARS", 1000)
    # Diversity before reranking: no single circular may take more slots.
    candidate_max_per_circular: int = _env_int(
        "RETRIEVAL_CANDIDATE_MAX_PER_CIRCULAR", 3
    )

    # ---- final evidence set --------------------------------------------- #
    final_k: int = _env_int("RETRIEVAL_FINAL_K", 6)
    max_per_circular: int = _env_int("RETRIEVAL_MAX_PER_CIRCULAR", 2)
    avoid_adjacent_chunks: bool = _env_bool("RETRIEVAL_AVOID_ADJACENT", True)

    # ---- confidence gate (provisional; calibrate on the evaluation set) -- #
    min_rerank_score: float = _env_float("RETRIEVAL_MIN_RERANK_SCORE", 0.10)
    strong_rerank_score: float = _env_float("RETRIEVAL_STRONG_RERANK_SCORE", 0.50)
    min_vector_score: float = _env_float("RETRIEVAL_MIN_VECTOR_SCORE", 0.30)
