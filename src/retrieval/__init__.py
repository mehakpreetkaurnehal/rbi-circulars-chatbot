"""
Retrieval layer for the RBI circular knowledge base.

Read-only: this package never writes to PostgreSQL.  It searches the stored
chunks (dense vectors + full-text) and returns ranked evidence with citations.

No API keys are used anywhere: the query embedder and the reranker are local
Hugging Face models (BGE-M3 and BGE reranker), loaded from the local cache.
"""

from .config import RetrievalConfig
from .pipeline import RetrievalEngine

__all__ = ["RetrievalConfig", "RetrievalEngine"]
