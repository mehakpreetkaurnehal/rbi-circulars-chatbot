"""
Checkpoint + resume management.
File: src/pipeline/checkpoint.py

Mirrors per-circular stage progress to a JSON file so the pipeline can resume
after interruption even before the DB is consulted. The DB (pipeline_stages)
remains the authoritative record.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from typing import Any, Dict, Optional

from .config import PIPELINE_CHECKPOINT_FILE, STAGE_ORDER


class PipelineCheckpoint:
    def __init__(self) -> None:
        self.path = PIPELINE_CHECKPOINT_FILE
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._data: Dict[str, Any] = {"last_updated": None, "records": {}}
        if self.path.is_file():
            try:
                self._data = json.loads(self.path.read_text(encoding="utf-8"))
            except Exception:
                pass
        self._data.setdefault("records", {})

    def get(self, doc_uid: str) -> Optional[Dict[str, Any]]:
        return self._data["records"].get(doc_uid)

    def stage_of(self, doc_uid: str) -> str:
        rec = self.get(doc_uid)
        return (rec or {}).get("stage", "PENDING")

    def at_least(self, doc_uid: str, stage: str) -> bool:
        cur = self.stage_of(doc_uid)
        return STAGE_ORDER.get(cur, 0) >= STAGE_ORDER.get(stage, 0)

    def set(self, doc_uid: str, stage: str, **fields: Any) -> None:
        with self._lock:
            rec = self._data["records"].get(doc_uid, {})
            # Never move a document backwards: re-entering an earlier stage must
            # not erase the fact that later stages already completed.
            current = rec.get("stage", "PENDING")
            if STAGE_ORDER.get(stage, 0) >= STAGE_ORDER.get(current, 0):
                rec["stage"] = stage
            rec.update(fields)
            rec["updated_at"] = datetime.now().isoformat(timespec="seconds")
            self._data["records"][doc_uid] = rec
            self._data["last_updated"] = rec["updated_at"]
            self._save()

    def _save(self) -> None:
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
        tmp.replace(self.path)