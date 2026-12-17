"""
Embedding generation with a local, free model (BGE-M3), batching, validation
and a durable cache.
File: src/pipeline/embeddings.py

Design
------
* Default provider is **local** ``BAAI/bge-m3`` (1024-d, 8192-token context,
  MIT licence).  No API keys and no per-token cost.
* The model is loaded once per process.  Inference is batched and guarded by a
  lock, so worker threads never run two forward passes at once.
* Vectors are L2-normalised (cosine similarity == dot product).
* A SQLite cache keyed by ``model + revision + dim + content_sha256`` means
  unchanged chunks are never re-embedded, and vectors from different models or
  dimensions can never be mixed.
* The remote (Gemini/OpenRouter) path is retained as an explicit opt-in but is
  never used by default and never required.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from .config import EmbedConfig

log = logging.getLogger("pipeline.embeddings")


# --------------------------------------------------------------------------- #
# Durable vector cache
# --------------------------------------------------------------------------- #
class EmbeddingCache:
    """SQLite-backed cache: namespaced key -> float32 vector."""

    def __init__(self, path: str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS embeddings (
                key             TEXT PRIMARY KEY,
                model           TEXT NOT NULL,
                revision        TEXT,
                dim             INTEGER NOT NULL,
                content_sha256  TEXT NOT NULL,
                vector          BLOB NOT NULL,
                created_at      TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        self._conn.commit()

    @staticmethod
    def make_key(model: str, revision: str, dim: int, sha: str) -> str:
        return f"{model}|rev={revision or 'unresolved'}|dim={dim}|{sha}"

    def get(self, key: str) -> Optional[List[float]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT vector, dim FROM embeddings WHERE key = ?", (key,)
            ).fetchone()
        if not row:
            return None
        blob, dim = row
        arr = np.frombuffer(blob, dtype=np.float32)
        if arr.size != dim:
            return None
        return arr.astype(np.float32).tolist()

    def put(
        self,
        key: str,
        model: str,
        revision: str,
        dim: int,
        sha: str,
        vec: List[float],
    ) -> None:
        arr = np.asarray(vec, dtype=np.float32)
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO embeddings
                    (key, model, revision, dim, content_sha256, vector)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (key, model, revision, dim, sha, arr.tobytes()),
            )
            self._conn.commit()

    def count(self) -> int:
        with self._lock:
            return int(self._conn.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0])

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass


# --------------------------------------------------------------------------- #
# Local sentence-transformers backend
# --------------------------------------------------------------------------- #
class LocalBackend:
    """Lazy-loaded local embedding model (default ``BAAI/bge-m3``)."""

    def __init__(self, cfg: EmbedConfig):
        self.cfg = cfg
        self._model = None
        self._load_lock = threading.Lock()
        self._infer_lock = threading.Lock()
        self.revision = cfg.revision or "unresolved"
        self.dim = cfg.dim

    def load(self):
        if self._model is not None:
            return self._model
        with self._load_lock:
            if self._model is not None:
                return self._model
            from sentence_transformers import SentenceTransformer

            log.info(
                "Loading local embedding model %s (device=%s)...",
                self.cfg.model,
                self.cfg.device,
            )
            model = SentenceTransformer(
                self.cfg.model,
                device=self.cfg.device,
                revision=self.cfg.revision or None,
                trust_remote_code=False,
            )
            try:
                model.max_seq_length = min(self.cfg.max_seq_length, model.max_seq_length)
            except Exception:
                model.max_seq_length = self.cfg.max_seq_length

            # sentence-transformers renamed this method; support both.
            get_dim = getattr(model, "get_embedding_dimension", None) or getattr(
                model, "get_sentence_embedding_dimension"
            )
            dim = int(get_dim())
            if dim != self.cfg.dim:
                raise RuntimeError(
                    f"Embedding dimension mismatch: {self.cfg.model} produces {dim}-d "
                    f"but EMBED_DIM={self.cfg.dim}. Refusing to mix dimensions."
                )

            revision = None
            try:
                revision = getattr(model[0].auto_model.config, "_commit_hash", None)
            except Exception:
                revision = None
            self.revision = revision or self.cfg.revision or "unresolved"
            self.dim = dim
            self._model = model
            log.info(
                "Loaded %s (dim=%d, revision=%s, max_seq_length=%d).",
                self.cfg.model,
                self.dim,
                self.revision,
                model.max_seq_length,
            )
            return model

    def encode(self, texts: List[str]) -> List[List[float]]:
        model = self.load()
        with self._infer_lock:  # single model process; serialise inference
            vecs = model.encode(
                texts,
                batch_size=max(1, self.cfg.batch_size),
                normalize_embeddings=self.cfg.normalize,
                convert_to_numpy=True,
                show_progress_bar=False,
            )
        return np.asarray(vecs, dtype=np.float32).tolist()


# --------------------------------------------------------------------------- #
# Public embedder
# --------------------------------------------------------------------------- #
class Embedder:
    def __init__(self, cfg: EmbedConfig, llm: Optional[Any] = None):
        self.cfg = cfg
        self.llm = llm
        self.cache = EmbeddingCache(cfg.cache_path)
        self.backend = LocalBackend(cfg) if cfg.is_local else None
        self.revision = cfg.revision or "unresolved"
        self.dim = cfg.dim
        self._init_lock = threading.Lock()
        self._ready = False

    # ------------------------------------------------------------------ #
    def _ensure_backend(self) -> None:
        if self._ready:
            return
        with self._init_lock:
            if self._ready:
                return
            if self.backend is not None:
                self.backend.load()
                self.revision = self.backend.revision
                self.dim = self.backend.dim
            self._ready = True

    def meta(self) -> Dict[str, Any]:
        return {
            "embedding_model": self.cfg.model,
            "embedding_dim": self.dim,
            "embedding_revision": self.revision,
        }

    def _cache_key(self, sha: str) -> str:
        return EmbeddingCache.make_key(self.cfg.model, self.revision, self.dim, sha)

    # ------------------------------------------------------------------ #
    def embed(
        self, chunks: List[Dict]
    ) -> Tuple[Dict[str, List[float]], Dict[str, str], Dict[str, Any]]:
        """Returns ``(sha -> vector, sha -> error, metadata)``.

        Cached vectors are reused; only new/changed chunks are encoded.
        """
        if not self.cfg.enabled:
            return (
                {},
                {c["content_sha256"]: "embedding provider disabled" for c in chunks},
                self.meta(),
            )

        if self.backend is not None:
            self._ensure_backend()

        result: Dict[str, List[float]] = {}
        errors: Dict[str, str] = {}
        pending: List[Dict] = []

        for c in chunks:
            sha = c["content_sha256"]
            cached = self.cache.get(self._cache_key(sha))
            if cached is not None and len(cached) == self.dim:
                result[sha] = cached
            else:
                pending.append(c)

        # Dedupe pending by content hash so identical text is encoded once.
        seen: set = set()
        uniq: List[Dict] = []
        for c in pending:
            sha = c["content_sha256"]
            if sha in seen:
                continue
            seen.add(sha)
            uniq.append(c)

        bs = max(1, self.cfg.batch_size)
        for start in range(0, len(uniq), bs):
            batch = uniq[start:start + bs]
            texts = [c["chunk_text"] for c in batch]
            try:
                if self.backend is not None:
                    vecs = self.backend.encode(texts)
                else:
                    vecs = self._encode_remote(texts)

                if len(vecs) != len(texts):
                    raise ValueError(f"count mismatch {len(vecs)}/{len(texts)}")

                for c, v in zip(batch, vecs):
                    sha = c["content_sha256"]
                    if len(v) != self.dim:
                        errors[sha] = f"dim mismatch {len(v)} != {self.dim}"
                        continue
                    if not np.all(np.isfinite(v)):
                        errors[sha] = "non-finite vector"
                        continue
                    vec = [float(x) for x in v]
                    result[sha] = vec
                    self.cache.put(
                        self._cache_key(sha),
                        self.cfg.model,
                        self.revision,
                        self.dim,
                        sha,
                        vec,
                    )
            except Exception as exc:  # noqa: BLE001
                log.warning(
                    "Batch embedding failed (%s); retrying one-by-one.",
                    type(exc).__name__,
                )
                for c in batch:
                    sha = c["content_sha256"]
                    try:
                        v = (
                            self.backend.encode([c["chunk_text"]])[0]
                            if self.backend is not None
                            else self._encode_remote([c["chunk_text"]])[0]
                        )
                        if len(v) != self.dim:
                            errors[sha] = f"dim mismatch {len(v)} != {self.dim}"
                            continue
                        vec = [float(x) for x in v]
                        result[sha] = vec
                        self.cache.put(
                            self._cache_key(sha),
                            self.cfg.model,
                            self.revision,
                            self.dim,
                            sha,
                            vec,
                        )
                    except Exception as exc2:  # noqa: BLE001
                        errors[sha] = f"{type(exc2).__name__}: {str(exc2)[:160]}"

        return result, errors, self.meta()

    # ------------------------------------------------------------------ #
    def _encode_remote(self, texts: List[str]) -> List[List[float]]:
        """Explicit opt-in remote fallback (kept for compatibility)."""
        if not self.llm or not getattr(self.llm.rotator, "available", False):
            raise RuntimeError("remote embedding requested but no API keys configured")
        self.llm.embed_model = self.cfg.model
        self.llm.embed_dim = self.cfg.dim
        return self.llm.embed_texts(texts)

    def close(self) -> None:
        self.cache.close()
