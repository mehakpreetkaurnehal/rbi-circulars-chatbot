"""
Configuration for the post-extraction pipeline stages.
File: src/pipeline/config.py

Centralises every knob for loading, image tracking, chunking and embeddings.
All values are read from environment variables (.env at project root) with
safe defaults, so the pipeline is fully configurable without code changes.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")

DATA_DIR = PROJECT_ROOT / "data"
PROCESSED_DIR = DATA_DIR / "processed"

# Inputs produced by the existing Stage-2 preprocessing
PROCESSED_JSON_DIR = PROCESSED_DIR / "json"
PROCESSED_MARKDOWN_DIR = PROCESSED_DIR / "markdown"

# New, isolated outputs produced by THIS pipeline (never overwrite Stage-2 files)
ENHANCED_MARKDOWN_DIR = PROCESSED_DIR / "markdown_enhanced"
CHUNKS_DIR = PROCESSED_DIR / "chunks"
PIPELINE_CHECKPOINT_FILE = PROCESSED_DIR / "checkpoints" / "pipeline_stages.json"
PIPELINE_REPORTS_DIR = PROCESSED_DIR / "checkpoints" / "reports"
LOGS_DIR = PROJECT_ROOT / "logs"
PIPELINE_LOG_FILE = LOGS_DIR / "pipeline.log"

# The seven ordered stages tracked per circular
STAGES = ["PENDING", "LOADED", "PREPROCESSED", "CHUNKED", "EMBEDDED", "STORED", "VERIFIED"]
STAGE_ORDER = {s: i for i, s in enumerate(STAGES)}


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


@dataclass(frozen=True)
class ChunkConfig:
    """Token-based chunking settings (tokenizer is configurable).

    Defaults target the 512-1024 token band required by the project:
    800 max tokens with a 140-token overlap (~17.5%).  The tokenizer is the
    SAME tokenizer the embedding model uses (BGE-M3 / XLM-RoBERTa), so token
    counts are exact rather than a proxy.
    """

    max_tokens: int = _env_int("CHUNK_MAX_TOKENS", 800)
    overlap_tokens: int = _env_int("CHUNK_OVERLAP_TOKENS", 140)
    min_tokens: int = _env_int("CHUNK_MIN_TOKENS", 40)
    # HuggingFace tokenizer id (defaults to the embedding model itself).
    tokenizer_name: str = os.getenv("TOKENIZER_NAME", "BAAI/bge-m3")
    tokenizer_revision: str = os.getenv("TOKENIZER_REVISION", "")


@dataclass(frozen=True)
class EmbedConfig:
    """Embedding generation settings (local, free by default)."""

    provider: str = os.getenv("EMBED_PROVIDER", "local")
    model: str = os.getenv("EMBEDDING_MODEL", "BAAI/bge-m3")
    dim: int = _env_int("EMBED_DIM", 1024)
    batch_size: int = _env_int("EMBED_BATCH_SIZE", 16)
    max_retries: int = _env_int("EMBED_MAX_RETRIES", 3)
    # Pinned model revision for reproducibility (resolved to the commit hash at
    # load time and stored next to every vector when left blank).
    revision: str = os.getenv("EMBEDDING_REVISION", "")
    device: str = os.getenv("EMBED_DEVICE", "cpu")
    normalize: bool = os.getenv("EMBED_NORMALIZE", "1").strip().lower() not in ("0", "false", "no")
    max_seq_length: int = _env_int("EMBED_MAX_SEQ_LENGTH", 1024)
    # Local, on-disk vector cache (SQLite; never re-embed unchanged chunks).
    cache_path: str = os.getenv(
        "EMBED_CACHE_PATH", str(PROCESSED_DIR / "checkpoints" / "embedding_cache.sqlite")
    )

    @property
    def gemini_keys(self) -> list[str]:
        return [k.strip() for k in os.getenv("GEMINI_KEYS", "").split(",") if k.strip()]

    @property
    def openrouter_keys(self) -> list[str]:
        return [k.strip() for k in os.getenv("API_KEYS", "").split(",") if k.strip()]

    @property
    def is_local(self) -> bool:
        return self.provider.strip().lower() in ("local", "bge-m3", "bge_m3", "sentence-transformers")

    @property
    def enabled(self) -> bool:
        # Local embeddings never need an API key.
        if self.is_local:
            return True
        return bool(self.gemini_keys or self.openrouter_keys)


@dataclass(frozen=True)
class ImageConfig:
    """Image extraction / tracking settings."""

    vlm_model: str = os.getenv("GEMINI_VLM_MODEL", "gemini-2.5-flash")
    # Ordered methods attempted per image (first success wins).
    methods: tuple = tuple(
        m.strip()
        for m in os.getenv(
            "IMAGE_METHODS", "rapid_latex_ocr,vlm_gemini,context_only"
        ).split(",")
        if m.strip()
    )
    # Safety cap so a huge circular cannot run away with API spend in one pass.
    max_vlm_images: int = _env_int("IMAGE_MAX_VLM", 60)

    @property
    def gemini_keys(self) -> list[str]:
        return [k.strip() for k in os.getenv("GEMINI_KEYS", "").split(",") if k.strip()]

    @property
    def openrouter_keys(self) -> list[str]:
        return [k.strip() for k in os.getenv("API_KEYS", "").split(",") if k.strip()]


CHUNK = ChunkConfig()
EMBED = EmbedConfig()
IMAGE = ImageConfig()


def ensure_directories() -> None:
    """Creates all pipeline output directories (idempotent)."""
    for folder in (
        ENHANCED_MARKDOWN_DIR / "active",
        ENHANCED_MARKDOWN_DIR / "withdrawn",
        CHUNKS_DIR / "active",
        CHUNKS_DIR / "withdrawn",
        PIPELINE_REPORTS_DIR,
        LOGS_DIR,
    ):
        folder.mkdir(parents=True, exist_ok=True)
