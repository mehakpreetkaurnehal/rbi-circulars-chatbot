"""
UI configuration.
File: ui/config.py

All values are optional environment variables with safe defaults. Nothing here
modifies existing pipeline configuration; it only imports project paths from
``src.pipeline.config`` (which loads ``.env``).
"""

from __future__ import annotations

import os
from pathlib import Path

from src.pipeline.config import PROCESSED_DIR, PROJECT_ROOT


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


# --------------------------------------------------------------------------- #
# Server
# --------------------------------------------------------------------------- #
UI_HOST = os.getenv("UI_HOST", "127.0.0.1")
UI_PORT = _env_int("UI_PORT", 8000)
UI_STATIC_DIR = Path(__file__).resolve().parent / "static"
UI_SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"

# --------------------------------------------------------------------------- #
# Local model provider (Ollama)
# --------------------------------------------------------------------------- #
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
# qwen2.5:7b is the recommended local answer-generation model for this corpus:
# strong instruction following, good numeric/JSON reliability, 32k context.
OLLAMA_ANSWER_MODEL = os.getenv("OLLAMA_ANSWER_MODEL", "qwen2.5:7b")
OLLAMA_NUM_CTX = _env_int("OLLAMA_NUM_CTX", 12288)
OLLAMA_NUM_PREDICT = _env_int("OLLAMA_NUM_PREDICT", 4096)
OLLAMA_TIMEOUT_SECONDS = _env_float("OLLAMA_TIMEOUT_SECONDS", 600.0)
OLLAMA_KEEP_ALIVE = os.getenv("OLLAMA_KEEP_ALIVE", "15m")
# Comma-separated substrings; models matching these are hidden from the picker
# because they are coding/embedding/medical-specialised rather than general
# regulatory answer models.
OLLAMA_EXCLUDE_SUBSTRINGS = tuple(
    part.strip().lower()
    for part in os.getenv(
        "OLLAMA_EXCLUDE_SUBSTRINGS", "coder,embed,nomic,medgemma"
    ).split(",")
    if part.strip()
)

# --------------------------------------------------------------------------- #
# Gemini provider (reuses GEMINI_KEYS from .env through run_answer_generation)
# --------------------------------------------------------------------------- #
_default_gemini_models = ["gemini-2.5-flash", "gemini-2.5-pro"]
_env_gemini_models = [
    item.strip()
    for item in os.getenv("GEMINI_MODELS", "").split(",")
    if item.strip()
]
_answer_model = os.getenv("ANSWER_MODEL") or os.getenv("GEMINI_ANSWER_MODEL")


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


GEMINI_MODELS = _dedupe(
    ([_answer_model] if _answer_model else [])
    + _env_gemini_models
    + _default_gemini_models
)
GEMINI_DEFAULT_MODEL = _answer_model or "gemini-2.5-flash"

# --------------------------------------------------------------------------- #
# Answer generation defaults
# --------------------------------------------------------------------------- #
ANSWER_TEMPERATURE = _env_float("ANSWER_TEMPERATURE", 0.0)
ANSWER_MAX_OUTPUT_TOKENS = _env_int("ANSWER_MAX_OUTPUT_TOKENS", 4096)
ANSWER_TOP_K = _env_int("ANSWER_TOP_K", 0)  # 0 => use RetrievalConfig.final_k
TABLE_ENRICHMENT_ENABLED = os.getenv("UI_TABLE_ENRICHMENT", "1").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)

# --------------------------------------------------------------------------- #
# Existing answer-generation outputs (auto-imported into the chat DB once)
# --------------------------------------------------------------------------- #
ANSWER_GENERATION_DIR = PROCESSED_DIR / "answer_generation"
