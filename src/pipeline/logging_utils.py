"""
Structured logging for the pipeline.
File: src/pipeline/logging_utils.py

Single sink -> logs/pipeline.log + stdout, with timestamps and an optional
circular-id prefix so every line is traceable.
"""

from __future__ import annotations

import logging
import sys

from .config import PIPELINE_LOG_FILE, LOGS_DIR

_CONFIGURED = False


def setup_logger() -> logging.Logger:
    global _CONFIGURED
    logger = logging.getLogger("pipeline")
    if not _CONFIGURED:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        logger.setLevel(logging.INFO)
        fmt = logging.Formatter(
            "%(asctime)s | %(levelname)-7s | %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
        )
        fh = logging.FileHandler(PIPELINE_LOG_FILE, encoding="utf-8")
        fh.setFormatter(fmt)
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        logger.addHandler(fh)
        logger.addHandler(sh)
        logger.propagate = False
        _CONFIGURED = True
    return logger


def log_doc(logger: logging.Logger, doc_uid: str, msg: str, level: int = logging.INFO) -> None:
    logger.log(level, "[%s] %s", doc_uid, msg)
