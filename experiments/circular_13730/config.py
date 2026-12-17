"""
========================================================================================
EXPERIMENT CONFIGURATION & LOGGER (CIRCULAR 13730 BENCHMARK)
File: experiments/circular_13730/config.py
========================================================================================
PURPOSE:
Resolves isolated paths inside experiments/circular_13730/, loads API key pools safely
from the root .env file (without modifying it), and sets up unified logging.
"""

import logging
import os
import sys
from pathlib import Path
from typing import List

from dotenv import load_dotenv

EXPERIMENT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = EXPERIMENT_DIR.parents[1]

# Read API key pools from root .env without altering root files
load_dotenv(PROJECT_ROOT / ".env", override=True)

TARGET_CIRCULAR_ID = "13730"
TARGET_URL = "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=13730&Mode=0"

ASSETS_DIR = EXPERIMENT_DIR / "raw_and_assets"
HTML_DIR = ASSETS_DIR / "html"
PDF_DIR = ASSETS_DIR / "pdf"
IMAGES_DIR = ASSETS_DIR / "images"
RAW_HTML_PATH = HTML_DIR / "circular_13730.html"
RAW_PDF_PATH = PDF_DIR / "circular_13730.pdf"
ASSET_MANIFEST_PATH = ASSETS_DIR / "assets_manifest.json"

OUTPUTS_DIR = EXPERIMENT_DIR / "outputs"
LOGS_DIR = EXPERIMENT_DIR / "logs"
LOG_FILE = LOGS_DIR / "circular_13730.log"
LOCAL_MODELS_DIR = EXPERIMENT_DIR / "local_models"

HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
LOCAL_VLM_MODEL = os.getenv("LOCAL_VLM_MODEL", "qwen2.5vl:3b")
GEMINI_MODEL = os.getenv("GEMINI_VLM_MODEL", "gemini-2.5-flash")
OPENROUTER_MODEL = os.getenv("OPENROUTER_VLM_MODEL", "google/gemini-2.5-flash")


def get_gemini_keys() -> List[str]:
    """Returns stripped non-empty GEMINI_KEYS list from .env."""
    return [k.strip() for k in os.getenv("GEMINI_KEYS", "").split(",") if k.strip()]


def get_openrouter_keys() -> List[str]:
    """Returns stripped non-empty API_KEYS (OpenRouter) list from .env."""
    return [k.strip() for k in os.getenv("API_KEYS", "").split(",") if k.strip()]


def ensure_experiment_dirs() -> None:
    """Creates all isolated subdirectories inside experiments/circular_13730/."""
    for folder in (HTML_DIR, PDF_DIR, IMAGES_DIR, OUTPUTS_DIR, LOGS_DIR, LOCAL_MODELS_DIR):
        folder.mkdir(parents=True, exist_ok=True)


def setup_logger(name: str = "exp_13730") -> logging.Logger:
    """Configures dual logging to experiments/circular_13730/logs/circular_13730.log and stdout."""
    ensure_experiment_dirs()
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger

    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s | %(levelname)-7s | %(message)s", "%Y-%m-%d %H:%M:%S")

    fh = logging.FileHandler(LOG_FILE, encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(fh)

    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    logger.addHandler(sh)
    return logger
