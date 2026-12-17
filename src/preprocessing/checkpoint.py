"""
========================================================================================
LOGGING & ATOMIC CHECKPOINT STATE MACHINE
File: src/preprocessing/checkpoint.py
========================================================================================
PURPOSE:
Tracks every processed circular cleanly so runs can pause, inspect .md outputs, resume
at 0 ms for already-processed items, and log detailed execution telemetry.

OUTPUTS:
- logs/preprocessing.log
- data/processed/checkpoints/preprocess_checkpoint.json (Master atomic state map)
- data/processed/checkpoints/reports/<doc_uid>.json     (Per-circular audit report)
"""

import hashlib
import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from .config import (
    PREPROCESS_CHECKPOINT_FILE,
    PREPROCESS_LOG_FILE,
    PREPROCESS_REPORTS_DIR,
)


def setup_logger(name: str = "rbi_preprocess") -> logging.Logger:
    """Initializes dual-sink logger writing to logs/preprocessing.log and stdout."""
    PREPROCESS_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger

    logger.setLevel(logging.INFO)
    fmt = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-7s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = logging.FileHandler(PREPROCESS_LOG_FILE, encoding="utf-8")
    file_handler.setFormatter(fmt)
    logger.addHandler(file_handler)

    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(fmt)
    logger.addHandler(stream_handler)
    return logger


def sha256_text(content: str) -> str:
    """Returns SHA-256 hex digest for verification of generated Markdown."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def atomic_write_json(target_path: Path, payload: Dict[str, Any]) -> None:
    """Writes JSON safely via a .tmp file before replacing the target."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.with_suffix(target_path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp_path, target_path)


class CheckpointManager:
    """Manages resumable checkpoint records for preprocessing and PostgreSQL sync."""

    def __init__(self, checkpoint_path: Path = PREPROCESS_CHECKPOINT_FILE):
        self.checkpoint_path = checkpoint_path
        self.state: Dict[str, Any] = self._load()

    def _load(self) -> Dict[str, Any]:
        if self.checkpoint_path.exists():
            try:
                return json.loads(self.checkpoint_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                return {"records": {}, "last_updated": None}
        return {"records": {}, "last_updated": None}

    def get(self, doc_uid: str) -> Optional[Dict[str, Any]]:
        """Returns existing checkpoint record for doc_uid if available."""
        return self.state.get("records", {}).get(doc_uid)

    def is_preprocessed(self, doc_uid: str) -> bool:
        """Returns True if circular already completed preprocessing and .md exists on disk."""
        rec = self.get(doc_uid)
        if not rec or rec.get("status") not in ("PREPROCESSED", "DB_SAVED"):
            return False
        md_path = rec.get("markdown_path")
        return bool(md_path and Path(md_path).is_file() and Path(md_path).stat().st_size > 0)

    def is_db_saved(self, doc_uid: str) -> bool:
        """Returns True if circular is already persisted into PostgreSQL."""
        rec = self.get(doc_uid)
        return bool(rec and rec.get("status") == "DB_SAVED")

    def mark_preprocessed(self, doc_uid: str, summary: Dict[str, Any]) -> None:
        """Records successful preprocessing + writes per-circular audit report."""
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        entry = {
            **summary,
            "doc_uid": doc_uid,
            "status": "PREPROCESSED",
            "updated_at": now_iso,
        }
        self.state.setdefault("records", {})[doc_uid] = entry
        self.state["last_updated"] = now_iso
        atomic_write_json(self.checkpoint_path, self.state)
        atomic_write_json(PREPROCESS_REPORTS_DIR / f"{doc_uid}.json", entry)

    def mark_db_saved(self, doc_uid: str) -> None:
        """Upgrades record status from PREPROCESSED -> DB_SAVED after PostgreSQL commit."""
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        rec = self.state.setdefault("records", {}).setdefault(doc_uid, {"doc_uid": doc_uid})
        rec["status"] = "DB_SAVED"
        rec["db_saved_at"] = now_iso
        rec["updated_at"] = now_iso
        self.state["last_updated"] = now_iso
        atomic_write_json(self.checkpoint_path, self.state)
        atomic_write_json(PREPROCESS_REPORTS_DIR / f"{doc_uid}.json", rec)

    def mark_failed(self, doc_uid: str, error_msg: str, metadata: Optional[Dict[str, Any]] = None) -> None:
        """Logs failure state cleanly without crashing the batch."""
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        entry = {
            **(metadata or {}),
            "doc_uid": doc_uid,
            "status": "FAILED",
            "error": error_msg,
            "updated_at": now_iso,
        }
        self.state.setdefault("records", {})[doc_uid] = entry
        self.state["last_updated"] = now_iso
        atomic_write_json(self.checkpoint_path, self.state)
        atomic_write_json(PREPROCESS_REPORTS_DIR / f"{doc_uid}.json", entry)
