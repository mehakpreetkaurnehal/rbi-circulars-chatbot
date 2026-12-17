"""
========================================================================================
PREPROCESSING CONFIGURATION & DIRECTORY MANAGER
File: src/preprocessing/config.py
========================================================================================
PURPOSE:
Resolves workspace paths, loads environment settings (.env), and auto-creates modular
output folders for processed images, markdown files, JSON packets, checkpoints, and logs.
"""

import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")

DATA_DIR = PROJECT_ROOT / "data"
RAW_DB_PATH = DATA_DIR / "rbi_withdrawn_circulars.db"
ACTIVE_CATALOG_JSON = DATA_DIR / "active_notifications.json"
WITHDRAWN_CATALOG_JSON = DATA_DIR / "all_withdrawn_circulars.json"

PROCESSED_DIR = DATA_DIR / "processed"
PROCESSED_IMAGES_DIR = PROCESSED_DIR / "images"
PROCESSED_MARKDOWN_DIR = PROCESSED_DIR / "markdown"
PROCESSED_JSON_DIR = PROCESSED_DIR / "json"
PREPROCESS_CHECKPOINT_DIR = PROCESSED_DIR / "checkpoints"
PREPROCESS_REPORTS_DIR = PREPROCESS_CHECKPOINT_DIR / "reports"
PREPROCESS_CHECKPOINT_FILE = PREPROCESS_CHECKPOINT_DIR / "preprocess_checkpoint.json"

LOGS_DIR = PROJECT_ROOT / "logs"
PREPROCESS_LOG_FILE = LOGS_DIR / "preprocessing.log"

HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.rbi.org.in/",
}


@dataclass(frozen=True)
class PgConfig:
    """PostgreSQL connection settings loaded strictly from environment variables."""

    host: str = os.getenv("PGHOST", "localhost")
    port: int = int(os.getenv("PGPORT", "5432"))
    database: str = os.getenv("PGDATABASE", "rbi_circulars")
    user: str = os.getenv("PGUSER", "")
    password: str = os.getenv("PGPASSWORD", "")
    database_url: str = os.getenv("DATABASE_URL", "")

    @property
    def is_configured(self) -> bool:
        """Returns True if explicit credentials or a DATABASE_URL are provided."""
        return bool(self.database_url or (self.user and self.password))


@dataclass(frozen=True)
class AgentConfig:
    """Optional external LLM/Vision Agent configuration for complex tables and images."""

    provider: str = os.getenv("LLM_PROVIDER", "")
    api_key: str = os.getenv("LLM_API_KEY", "")
    model: str = os.getenv("LLM_MODEL", "")

    @property
    def is_enabled(self) -> bool:
        """Returns True if an LLM API key is configured."""
        return bool(self.api_key and self.provider)


def ensure_directories() -> None:
    """Creates all modular output directories if they do not exist."""
    for folder in (
        PROCESSED_IMAGES_DIR / "active",
        PROCESSED_IMAGES_DIR / "withdrawn",
        PROCESSED_MARKDOWN_DIR / "active",
        PROCESSED_MARKDOWN_DIR / "withdrawn",
        PROCESSED_JSON_DIR / "active",
        PROCESSED_JSON_DIR / "withdrawn",
        PREPROCESS_REPORTS_DIR,
        LOGS_DIR,
    ):
        folder.mkdir(parents=True, exist_ok=True)
