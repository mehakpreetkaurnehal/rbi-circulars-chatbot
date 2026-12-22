"""
Local cross-encoder reranker (no API key, no network at query time).
File: src/retrieval/reranker.py

Default model: ``BAAI/bge-reranker-base`` (already in the local Hugging Face
cache, ~1.1 GB, CPU-friendly).  It reads the question and a chunk jointly and
returns a 0..1 relevance probability (the model's Sigmoid head), which is much
more precise than cosine similarity alone.

If the model is not cached, loading fails with a clear message instead of
silently calling an external API.
"""

from __future__ import annotations

import logging
import math
import threading
from typing import List, Sequence

from .config import RetrievalConfig

log = logging.getLogger("retrieval.reranker")


def _sigmoid(value: float) -> float:
    if value >= 0:
        return 1.0 / (1.0 + math.exp(-value))
    exp_value = math.exp(value)
    return exp_value / (1.0 + exp_value)


class LocalReranker:
    def __init__(self, cfg: RetrievalConfig):
        self.cfg = cfg
        self._model = None
        self._already_probability = False
        self._lock = threading.Lock()

    def load(self):
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is not None:
                return self._model
            from sentence_transformers import CrossEncoder

            log.info(
                "Loading local reranker %s (device=%s)...",
                self.cfg.rerank_model,
                self.cfg.rerank_device,
            )
            try:
                self._model = CrossEncoder(
                    self.cfg.rerank_model,
                    device=self.cfg.rerank_device,
                    local_files_only=self.cfg.rerank_local_only,
                )
            except Exception as exc:  # noqa: BLE001
                raise RuntimeError(
                    f"Could not load local reranker '{self.cfg.rerank_model}': {exc}. "
                    "Download it once (no API key needed) with:\n"
                    f"  python -c \"from sentence_transformers import CrossEncoder; "
                    f"CrossEncoder('{self.cfg.rerank_model}')\"\n"
                    "or run with --no-rerank."
                ) from exc
            activation = getattr(self._model, "activation_fn", None)
            self._already_probability = (
                activation is not None
                and activation.__class__.__name__.lower().startswith("sigmoid")
            )
            log.info("Reranker ready.")
            return self._model

    def score(self, question: str, texts: Sequence[str]) -> List[float]:
        """Relevance probability (0..1) for each (question, text) pair.

        Some cross-encoders (BGE reranker) already apply their Sigmoid head;
        others (MiniLM) return raw logits.  We normalise to 0..1 either way so
        the confidence gate and output are consistent across local models.
        """
        if not texts:
            return []
        model = self.load()
        pairs = [(question, text) for text in texts]
        scores = model.predict(
            pairs,
            batch_size=max(1, self.cfg.rerank_batch_size),
            show_progress_bar=False,
        )
        values = [float(s) for s in scores]
        if self._already_probability:
            return values
        return [_sigmoid(value) for value in values]
