"""
Answer-generation runner for the RBI circular knowledge base.

File: run_answer_generation.py  (project root; standalone; does not change the
retrieval package or any other existing code).

What it does
------------
* Reads the question CSV (default: test_question-21.csv), in file order.
* Runs the existing local retrieval + local reranker (ACTIVE circulars only).
* Optionally enriches evidence with table markdown from ``circular_tables``
  when a retrieved chunk contains a ``<!-- TABLE: <id> -->`` marker but not
  the table body (needed for some Table questions).
* Calls Gemini for grounded answer generation, using GEMINI_KEYS in rotation.
* Appends ONE complete JSONL record per question immediately after it finishes
  (plus a flat summary CSV row), so a failure never loses earlier answers and
  the next run can skip completed questions and continue from the next one.

Usage
-----
    .\\venv\\Scripts\\python.exe run_answer_generation.py --help

    # Process the whole CSV; safe to re-run to resume
    .\\venv\\Scripts\\python.exe run_answer_generation.py

    # Small pilot
    .\\venv\\Scripts\\python.exe run_answer_generation.py --limit 5

    # Process from a specific Question_ID
    .\\venv\\Scripts\\python.exe run_answer_generation.py --start-id Q037 --limit 1

Default output (new files, data/ is gitignored):
    data/processed/answer_generation/<model>_answers.jsonl
    data/processed/answer_generation/<model>_answers_summary.csv

No API key is ever written to logs or output files. Only key aliases such as
``gemini_key_2`` are recorded.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import logging
import os
import re
import sys
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from dotenv import load_dotenv

from src.pipeline import db as pipeline_db
from src.pipeline.config import PROCESSED_DIR, PROJECT_ROOT
from src.retrieval.config import RetrievalConfig
from src.retrieval.pipeline import RetrievalEngine, format_context

load_dotenv(PROJECT_ROOT / ".env")

log = logging.getLogger("answer_generation")

DEFAULT_INPUT = PROJECT_ROOT / "test_question-21.csv"
DEFAULT_OUTPUT_DIR = PROCESSED_DIR / "answer_generation"
DEFAULT_MODEL = os.getenv("ANSWER_MODEL") or os.getenv("GEMINI_ANSWER_MODEL") or "gemini-2.5-flash"

PROMPT_VERSION = "answer_generation_v1"
RECORD_SCHEMA_VERSION = "answer_generation_record_v1"

SYSTEM_PROMPT = """You are a regulatory question-answering assistant for the Reserve Bank of India (RBI).

STRICT RULES:
1. Answer ONLY from the provided ACTIVE RBI circular evidence block below. Do not use outside knowledge, memory, or assumptions.
2. The evidence contains ONLY ACTIVE circulars. If the question asks about withdrawn material and the evidence does not explicitly support an answer, refuse with answer_status "insufficient_evidence". Never quote withdrawn content as active content.
3. If the evidence is missing, weak, or does not contain enough information, set answer_status to "insufficient_evidence" and briefly say what is missing. Do not guess.
4. Every factual statement must be supported by the evidence. Cite every evidence item you rely on.
5. Copy numeric values, dates, units, reference numbers, circular IDs, chunk IDs and section headings EXACTLY from the evidence.
6. Keep the answer concise, accurate and directly responsive to the question.

Return ONLY a valid JSON object with this exact shape:
{
  "answer_status": "answered" or "insufficient_evidence",
  "answer": "The answer text, or a brief refusal reason when insufficient evidence.",
  "citations": [
    {
      "evidence_number": 1,
      "circular_id": "exact circular_id from the evidence item",
      "reference": "exact reference shown for the evidence item",
      "chunk_id": "exact chunk= ID shown for the evidence item",
      "section": "exact section shown for the evidence item",
      "quote": "optional short verbatim supporting quote from the chunk"
    }
  ]
}
Rules for citations:
- evidence_number is the [n] number in the evidence block (1-based).
- citation values must be copied exactly from that evidence item.
- Use an empty citations list only when answer_status is "insufficient_evidence".
- Return JSON only: no markdown fences and no extra text."""

TABLE_MARKER_RE = re.compile(
    r"<!--\s*TABLE:\s*([A-Za-z0-9_]+_tbl_[A-Za-z0-9_]+)"
)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _slug(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("_") or "model"


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _load_gemini_keys() -> List[str]:
    """Load Gemini keys from env; never print or persist key values."""
    raw = ""
    for name in ("GEMINI_KEYS", "GEMINI_API_KEYS", "GEMINI_API_KEY"):
        value = os.getenv(name, "").strip()
        if value:
            raw = value
            break
    if not raw:
        return []
    keys: List[str] = []
    seen = set()
    for token in re.split(r"[,\n\r]+", raw):
        key = token.strip().strip('"').strip("'")
        if key and key not in seen:
            seen.add(key)
            keys.append(key)
    return keys


def _redact(text: Any, secrets: Sequence[str]) -> str:
    out = str(text or "")
    for secret in secrets:
        if secret and secret in out:
            out = out.replace(secret, "<redacted-key>")
    return out


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    if hasattr(value, "value"):
        try:
            return _jsonable(value.value)
        except Exception:  # noqa: BLE001
            pass
    if hasattr(value, "model_dump"):
        try:
            return _jsonable(value.model_dump())
        except Exception:  # noqa: BLE001
            pass
    return str(value)


def _question_from_row(row: Dict[str, str]) -> str:
    for key in ("Question", "question"):
        value = (row.get(key) or "").strip()
        if value:
            return value
    return ""


def _qid_from_row(row: Dict[str, str], row_number: int) -> str:
    for key in ("Question_ID", "qid", "question_id"):
        value = (row.get(key) or "").strip()
        if value:
            return value
    return f"row_{row_number}"


def _load_input_rows(path: Path) -> List[Tuple[int, str, Dict[str, str], str]]:
    if not path.exists():
        raise FileNotFoundError(f"Input CSV not found: {path}")
    rows: List[Tuple[int, str, Dict[str, str], str]] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"Input CSV has no header: {path}")
        has_question = any(c in reader.fieldnames for c in ("Question", "question"))
        if not has_question:
            raise ValueError(
                "Input CSV must contain a 'Question' (or 'question') column. "
                f"Found: {reader.fieldnames}"
            )
        for index, row in enumerate(reader, start=1):
            question = _question_from_row(row)
            if not question:
                continue
            qid = _qid_from_row(row, index)
            rows.append((index, qid, row, question))
    if not rows:
        raise ValueError(f"No non-empty questions found in {path}")
    return rows


# --------------------------------------------------------------------------- #
# Table enrichment (read-only)
# --------------------------------------------------------------------------- #
def _normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _markdown_already_present(text: str, markdown: str) -> bool:
    """Best-effort check so already-retrieved table bodies are not duplicated."""
    if not markdown.strip():
        return True
    hay = _normalize_ws(text)
    needle = _normalize_ws(markdown)
    if needle and needle in hay:
        return True
    # Many persisted table bodies start with a markdown header/row; checking a
    # representative prefix is enough to avoid appending a duplicate copy.
    for line in markdown.splitlines():
        cleaned = _normalize_ws(line)
        if len(cleaned) >= 40 and cleaned in hay:
            return True
    return False


def _enrich_evidence_tables(
    conn,
    result: Dict[str, Any],
    enabled: bool = True,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Return (evidence_result_for_context, enrichment_log).

    Only tables belonging to the SAME ACTIVE evidence document are appended.
    The original retrieval result saved in the JSONL is not mutated.
    """
    enrichments: List[Dict[str, Any]] = []
    if not enabled:
        return result, enrichments

    enriched_evidence: List[Dict[str, Any]] = []
    for number, item in enumerate(result.get("evidence", []) or [], start=1):
        item_copy = dict(item)
        original_text = str(item_copy.get("text") or "")
        new_text = original_text
        table_ids = list(dict.fromkeys(TABLE_MARKER_RE.findall(original_text)))
        for table_id in table_ids:
            entry: Dict[str, Any] = {
                "evidence_number": number,
                "chunk_id": item_copy.get("chunk_id"),
                "doc_uid": item_copy.get("doc_uid"),
                "circular_id": item_copy.get("circular_id"),
                "table_id": table_id,
                "added": False,
                "found": False,
                "already_present": False,
            }
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT t.table_id, t.doc_uid, t.row_count, t.col_count,
                               t.table_markdown
                        FROM circular_tables t
                        JOIN circulars c ON c.doc_uid = t.doc_uid
                        WHERE t.table_id = %s
                          AND t.doc_uid = %s
                          AND c.lifecycle_status = 'ACTIVE'
                        """,
                        (table_id, item_copy.get("doc_uid")),
                    )
                    row = cur.fetchone()
            except Exception as exc:  # noqa: BLE001
                entry["error"] = f"{type(exc).__name__}: {exc}"
                enrichments.append(entry)
                continue

            if not row:
                entry["error"] = "table not found for this ACTIVE document"
                enrichments.append(entry)
                continue

            table_id_db, doc_uid_db, row_count, col_count, markdown = row
            markdown = str(markdown or "")
            entry.update(
                {
                    "found": True,
                    "doc_uid": doc_uid_db,
                    "row_count": row_count,
                    "col_count": col_count,
                }
            )
            if not markdown.strip():
                entry["error"] = "empty table_markdown"
            elif _markdown_already_present(original_text, markdown):
                entry["already_present"] = True
            else:
                new_text += (
                    f"\n\n[Table content retrieved from circular_tables for "
                    f"{table_id_db} — same ACTIVE circular, same evidence item]\n"
                    f"{markdown}"
                )
                entry["added"] = True
                entry["chars_added"] = len(markdown)
            enrichments.append(entry)

        item_copy["text"] = new_text
        enriched_evidence.append(item_copy)

    enriched_result = dict(result)
    enriched_result["evidence"] = enriched_evidence
    return enriched_result, enrichments


# --------------------------------------------------------------------------- #
# Gemini key pool + generation
# --------------------------------------------------------------------------- #
class GenerationError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        category: str,
        status_code: Optional[int] = None,
        rotate: bool = False,
        disable_key: bool = False,
        cooldown_seconds: float = 0.0,
        raw_text: Optional[str] = None,
        response_meta: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(message)
        self.category = category
        self.status_code = status_code
        self.rotate = rotate
        self.disable_key = disable_key
        self.cooldown_seconds = cooldown_seconds
        self.raw_text = raw_text
        self.response_meta = response_meta or {}


class GeminiKeyPool:
    """Round-robin Gemini keys with cooldown / disable on key failures."""

    def __init__(self, keys: Sequence[str], cooldown_seconds: float = 60.0):
        self._keys = tuple(k for k in keys if k)
        if not self._keys:
            raise ValueError("No Gemini API keys configured (GEMINI_KEYS is empty).")
        self._aliases = tuple(f"gemini_key_{i}" for i in range(1, len(self._keys) + 1))
        self._cooldowns = [0.0] * len(self._keys)
        self._disabled = [False] * len(self._keys)
        self._cursor = 0
        self.cooldown_seconds = max(1.0, float(cooldown_seconds))

    def __len__(self) -> int:
        return len(self._keys)

    def key_for(self, index: int) -> str:
        return self._keys[index]

    def alias_for(self, index: int) -> str:
        return self._aliases[index]

    def secrets(self) -> Sequence[str]:
        return self._keys

    def available_indices(self) -> List[int]:
        now = time.monotonic()
        out: List[int] = []
        n = len(self._keys)
        for offset in range(n):
            idx = (self._cursor + offset) % n
            if self._disabled[idx]:
                continue
            if self._cooldowns[idx] > now:
                continue
            out.append(idx)
        return out

    def next_available_wait(self) -> Optional[float]:
        now = time.monotonic()
        waits = [
            self._cooldowns[i] - now
            for i in range(len(self._keys))
            if not self._disabled[i] and self._cooldowns[i] > now
        ]
        return min(waits) if waits else None

    def mark_success(self, index: int) -> None:
        self._cooldowns[index] = 0.0
        self._cursor = (index + 1) % len(self._keys)

    def mark_failure(self, index: int, err: GenerationError) -> None:
        if err.disable_key:
            self._disabled[index] = True
        if err.cooldown_seconds > 0:
            self._cooldowns[index] = max(
                self._cooldowns[index],
                time.monotonic() + err.cooldown_seconds,
            )
        self._cursor = (index + 1) % len(self._keys)

    def snapshot(self) -> Dict[str, Any]:
        now = time.monotonic()
        return {
            "total_keys": len(self._keys),
            "disabled_keys": sum(1 for x in self._disabled if x),
            "cooling_keys": sum(
                1
                for i in range(len(self._keys))
                if not self._disabled[i] and self._cooldowns[i] > now
            ),
        }


def _status_code_and_message(exc: BaseException) -> Tuple[Optional[int], str]:
    status_code: Optional[int] = None
    for attr in ("code", "status_code", "status"):
        value = getattr(exc, attr, None)
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            status_code = value
            break
        if isinstance(value, str) and value.strip().isdigit():
            status_code = int(value.strip())
            break
    message = getattr(exc, "message", None)
    if not message:
        message = str(exc)
    return status_code, str(message)


def _classify_api_exception(exc: BaseException, secrets: Sequence[str]) -> GenerationError:
    name = type(exc).__name__
    lower_name = name.lower()
    status_code, raw_message = _status_code_and_message(exc)
    message = _redact(raw_message, secrets)
    lowered = message.lower()

    # Timeout / network exceptions usually arrive as httpx/requests exceptions.
    is_timeout = "timeout" in lower_name or "timed out" in lowered
    is_network = any(
        token in lower_name
        for token in ("connection", "network", "remoteprotocol", "proxy")
    )

    # Gemini sometimes reports an invalid/expired key as HTTP 400 with
    # API_KEY_INVALID rather than 401.
    key_problem = (
        "api_key_invalid" in lowered
        or "api key not valid" in lowered
        or "api key expired" in lowered
        or "api key is invalid" in lowered
        or "invalid api key" in lowered
        or "invalid_api_key" in lowered
    )

    if key_problem or status_code in (401, 403):
        return GenerationError(
            f"Gemini authentication/key error: {message}",
            category="auth",
            status_code=status_code,
            rotate=True,
            disable_key=True,
        )

    if status_code == 429 or "resource_exhausted" in lowered or "rate limit" in lowered or "quota" in lowered:
        return GenerationError(
            f"Gemini rate limit / quota error: {message}",
            category="rate_limit",
            status_code=status_code,
            rotate=True,
            cooldown_seconds=60.0,
        )

    if is_timeout or is_network:
        return GenerationError(
            f"Gemini network/timeout error: {message}",
            category="timeout" if is_timeout else "network",
            status_code=status_code,
            rotate=True,
            cooldown_seconds=15.0,
        )

    if status_code is not None and 500 <= status_code <= 599:
        return GenerationError(
            f"Gemini server error: {message}",
            category="server",
            status_code=status_code,
            rotate=True,
            cooldown_seconds=15.0,
        )

    if any(token in lowered for token in ("safety", "blocked", "prohibited", "policy")):
        return GenerationError(
            f"Gemini blocked the request/response: {message}",
            category="blocked",
            status_code=status_code,
            rotate=False,
        )

    # Other 4xx / validation errors are not key-specific; rotating will not help.
    return GenerationError(
        f"Gemini API error ({name}, status={status_code}): {message}",
        category="invalid_request" if status_code and 400 <= status_code < 500 else "api_error",
        status_code=status_code,
        rotate=False,
    )


def _extract_text_from_response(resp: Any) -> str:
    try:
        text = resp.text
    except Exception:  # noqa: BLE001
        text = None
    if isinstance(text, str) and text.strip():
        return text
    # Fallback: walk candidate parts.
    parts_text: List[str] = []
    for candidate in getattr(resp, "candidates", None) or []:
        content = getattr(candidate, "content", None)
        for part in getattr(content, "parts", None) or []:
            part_text = getattr(part, "text", None)
            if isinstance(part_text, str):
                parts_text.append(part_text)
    return "".join(parts_text)


def _normalize_finish_reason(value: Any) -> Optional[str]:
    if value is None:
        return None
    raw = getattr(value, "value", value)
    return str(raw)


def _extract_response_meta(resp: Any, raw_text: str) -> Dict[str, Any]:
    candidates = list(getattr(resp, "candidates", None) or [])
    finish_reason = None
    safety_ratings: Optional[List[Dict[str, Any]]] = None
    if candidates:
        first = candidates[0]
        finish_reason = _normalize_finish_reason(getattr(first, "finish_reason", None))
        ratings = getattr(first, "safety_ratings", None)
        if ratings:
            safety_ratings = [
                {
                    "category": _normalize_finish_reason(getattr(r, "category", None)),
                    "probability": _normalize_finish_reason(getattr(r, "probability", None)),
                    "blocked": getattr(r, "blocked", None),
                }
                for r in ratings
            ]

    prompt_feedback = getattr(resp, "prompt_feedback", None)
    prompt_block_reason = None
    if prompt_feedback is not None:
        prompt_block_reason = _normalize_finish_reason(
            getattr(prompt_feedback, "block_reason", None)
        )

    usage: Dict[str, Any] = {}
    usage_meta = getattr(resp, "usage_metadata", None)
    if usage_meta is not None:
        for field in (
            "prompt_token_count",
            "candidates_token_count",
            "total_token_count",
            "thoughts_token_count",
            "cached_content_token_count",
        ):
            value = getattr(usage_meta, field, None)
            if isinstance(value, int):
                usage[field] = value

    return {
        "model_version": getattr(resp, "model_version", None),
        "response_id": getattr(resp, "response_id", None),
        "finish_reason": finish_reason,
        "prompt_block_reason": prompt_block_reason,
        "safety_ratings": safety_ratings,
        "usage": usage,
        "raw_text_chars": len(raw_text or ""),
    }


def _parse_json_object(raw_text: str) -> Dict[str, Any]:
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("empty response text")
    # Remove optional markdown fences.
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2 and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        # Find the first JSON object embedded in stray prose.
        decoder = json.JSONDecoder()
        obj = None
        for match in re.finditer(r"\{", text):
            try:
                candidate, _ = decoder.raw_decode(text[match.start():])
            except json.JSONDecodeError:
                continue
            if isinstance(candidate, dict):
                obj = candidate
                break
        if obj is None:
            raise ValueError("response is not valid JSON object text")
    if not isinstance(obj, dict):
        raise ValueError(f"expected JSON object, got {type(obj).__name__}")
    return obj


def _normalize_answer(parsed: Dict[str, Any]) -> Tuple[str, str, List[Dict[str, Any]]]:
    status_raw = str(
        parsed.get("answer_status")
        or parsed.get("status")
        or ""
    ).strip().lower().replace("-", "_").replace(" ", "_")

    if status_raw in ("answered", "answer", "success", "ok"):
        answer_status = "answered"
    elif status_raw in (
        "insufficient_evidence",
        "insufficient",
        "refused",
        "refusal",
        "cannot_answer",
        "not_found",
        "no_answer",
        "unanswerable",
    ):
        answer_status = "insufficient_evidence"
    else:
        raise ValueError(f"unrecognized answer_status: {status_raw!r}")

    answer = parsed.get("answer")
    if answer is None:
        answer = parsed.get("answer_text") or parsed.get("response") or ""
    if not isinstance(answer, str):
        answer = str(answer)
    answer = answer.strip()
    if not answer:
        raise ValueError("response JSON has empty 'answer'")

    raw_citations = parsed.get("citations")
    citations: List[Dict[str, Any]] = []
    if isinstance(raw_citations, list):
        for item in raw_citations:
            if not isinstance(item, dict):
                continue
            evidence_number = item.get("evidence_number")
            try:
                evidence_number = int(evidence_number)
            except (TypeError, ValueError):
                evidence_number = None
            citations.append(
                {
                    "evidence_number": evidence_number,
                    "circular_id": _opt_str(item.get("circular_id")),
                    "reference": _opt_str(item.get("reference")),
                    "chunk_id": _opt_str(item.get("chunk_id")),
                    "section": _opt_str(item.get("section")),
                    "quote": _opt_str(item.get("quote")),
                }
            )
    return answer_status, answer, citations


def _opt_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _validate_citations(
    citations: Sequence[Dict[str, Any]],
    evidence: Sequence[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    by_number: Dict[int, Dict[str, Any]] = {
        i: item for i, item in enumerate(evidence, start=1)
    }
    by_chunk: Dict[str, Tuple[int, Dict[str, Any]]] = {}
    for i, item in enumerate(evidence, start=1):
        chunk_id = _opt_str(item.get("chunk_id"))
        if chunk_id:
            by_chunk[chunk_id] = (i, item)

    validated: List[Dict[str, Any]] = []
    valid_count = 0
    for citation in citations:
        errors: List[str] = []
        number = citation.get("evidence_number")
        chunk_id = citation.get("chunk_id")
        resolved_number: Optional[int] = None
        resolved_item: Optional[Dict[str, Any]] = None

        if chunk_id and chunk_id in by_chunk:
            resolved_number, resolved_item = by_chunk[chunk_id]
        elif isinstance(number, int) and number in by_number:
            resolved_number = number
            resolved_item = by_number[number]

        if resolved_item is None:
            errors.append("citation does not match any retrieved evidence chunk")
        else:
            if number is None:
                errors.append("missing evidence_number")
            elif number != resolved_number:
                errors.append("evidence_number mismatch")
            if not chunk_id:
                errors.append("missing chunk_id")
            elif chunk_id != _opt_str(resolved_item.get("chunk_id")):
                errors.append("chunk_id mismatch")
            expected_cid = _opt_str(resolved_item.get("circular_id"))
            cid = citation.get("circular_id")
            if not cid:
                errors.append("missing circular_id")
            elif expected_cid and cid != expected_cid:
                errors.append("circular_id mismatch")
            expected_ref = _opt_str(
                resolved_item.get("rbi_circular_no")
                or resolved_item.get("circular_number")
            )
            ref = citation.get("reference")
            if ref and expected_ref and ref != expected_ref:
                errors.append("reference mismatch")
            expected_section = _opt_str(resolved_item.get("section_heading"))
            section = citation.get("section")
            if section and expected_section and section != expected_section:
                errors.append("section mismatch")

        is_valid = not errors
        if is_valid:
            valid_count += 1

        resolved_canonical: Optional[Dict[str, Any]] = None
        if resolved_item is not None:
            resolved_canonical = {
                "evidence_number": resolved_number,
                "circular_id": resolved_item.get("circular_id"),
                "reference": resolved_item.get("rbi_circular_no")
                or resolved_item.get("circular_number"),
                "chunk_id": resolved_item.get("chunk_id"),
                "section": resolved_item.get("section_heading"),
            }
        validated.append(
            {
                "raw": dict(citation),
                "valid": is_valid,
                "errors": errors,
                "resolved": resolved_canonical,
            }
        )

    total = len(citations)
    summary = {
        "provided": total,
        "valid": valid_count,
        "invalid": total - valid_count,
        "has_citations": total > 0,
        "all_valid": valid_count == total,
    }
    return validated, summary


class GeminiAnswerGenerator:
    """Thin wrapper around google-genai with Gemini key rotation."""

    def __init__(
        self,
        pool: GeminiKeyPool,
        *,
        model: str = DEFAULT_MODEL,
        temperature: float = 0.0,
        max_output_tokens: int = 4096,
    ):
        self.pool = pool
        self.model = model
        self.temperature = temperature
        self.max_output_tokens = max_output_tokens
        self._clients: Dict[int, Any] = {}
        try:
            from google import genai  # noqa: F401
            from google.genai import types as genai_types  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(
                "google-genai is required for answer generation. Install it in the venv."
            ) from exc

    def _client(self, index: int) -> Any:
        if index not in self._clients:
            from google import genai

            self._clients[index] = genai.Client(api_key=self.pool.key_for(index))
        return self._clients[index]

    def _call_once(self, index: int, system_prompt: str, user_prompt: str) -> Any:
        from google.genai import types as genai_types

        client = self._client(index)
        config = genai_types.GenerateContentConfig(
            system_instruction=system_prompt,
            temperature=self.temperature,
            max_output_tokens=self.max_output_tokens,
            response_mime_type="application/json",
        )
        return client.models.generate_content(
            model=self.model,
            contents=user_prompt,
            config=config,
        )

    def _handle_response(self, resp: Any) -> Dict[str, Any]:
        raw_text = _extract_text_from_response(resp)
        meta = _extract_response_meta(resp, raw_text)
        finish_reason = (meta.get("finish_reason") or "").upper()
        block_reason = (meta.get("prompt_block_reason") or "").upper()

        blocked_markers = (
            "SAFETY",
            "RECITATION",
            "BLOCKLIST",
            "PROHIBITED",
            "SPII",
            "OTHER",
        )
        if block_reason and block_reason not in ("BLOCK_REASON_UNSPECIFIED", "NONE"):
            raise GenerationError(
                f"Gemini blocked the prompt/response: {block_reason}",
                category="blocked",
                rotate=False,
                raw_text=raw_text,
                response_meta=meta,
            )
        if any(marker in finish_reason for marker in blocked_markers) and not raw_text.strip():
            raise GenerationError(
                f"Gemini blocked generation: finish_reason={finish_reason}",
                category="blocked",
                rotate=False,
                raw_text=raw_text,
                response_meta=meta,
            )

        try:
            parsed = _parse_json_object(raw_text)
            answer_status, answer, citations = _normalize_answer(parsed)
        except Exception as exc:  # noqa: BLE001
            raise GenerationError(
                f"Model response could not be parsed/validated ({type(exc).__name__}: {exc})",
                category="malformed_response",
                rotate=False,
                raw_text=raw_text,
                response_meta=meta,
            ) from exc

        return {
            "answer_status": answer_status,
            "answer": answer,
            "citations": citations,
            "parsed": parsed,
            "raw_text": raw_text,
            "response_meta": meta,
        }

    def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
    ) -> Dict[str, Any]:
        attempts: List[Dict[str, Any]] = []
        indices = self.pool.available_indices()
        if not indices:
            wait = self.pool.next_available_wait()
            detail = f"next key cooldown in {wait:.1f}s" if wait else "all keys disabled/exhausted"
            raise GenerationError(
                f"No Gemini keys currently available ({detail}).",
                category="keys_unavailable",
                rotate=False,
            )

        last_error: Optional[GenerationError] = None
        for key_index in indices:
            alias = self.pool.alias_for(key_index)
            started = time.perf_counter()
            try:
                resp = self._call_once(key_index, system_prompt, user_prompt)
                result = self._handle_response(resp)
                elapsed = (time.perf_counter() - started) * 1000.0
                self.pool.mark_success(key_index)
                attempts.append(
                    {
                        "attempt": len(attempts) + 1,
                        "key_alias": alias,
                        "outcome": "success",
                        "latency_ms": round(elapsed, 1),
                    }
                )
                result["attempts"] = attempts
                result["key_alias"] = alias
                result["key_pool"] = self.pool.snapshot()
                return result
            except GenerationError as err:
                elapsed = (time.perf_counter() - started) * 1000.0
                last_error = err
                attempts.append(
                    {
                        "attempt": len(attempts) + 1,
                        "key_alias": alias,
                        "outcome": "blocked" if err.category == "blocked" else "error",
                        "category": err.category,
                        "status_code": err.status_code,
                        "message": _redact(str(err), self.pool.secrets())[:500],
                        "latency_ms": round(elapsed, 1),
                    }
                )
                if err.category == "blocked":
                    err.response_meta = {**err.response_meta, "attempts": attempts}
                    raise
                self.pool.mark_failure(key_index, err)
                if not err.rotate:
                    err.response_meta = {**err.response_meta, "attempts": attempts}
                    raise
                continue
            except Exception as exc:  # noqa: BLE001
                err = _classify_api_exception(exc, self.pool.secrets())
                elapsed = (time.perf_counter() - started) * 1000.0
                last_error = err
                attempts.append(
                    {
                        "attempt": len(attempts) + 1,
                        "key_alias": alias,
                        "outcome": "error",
                        "category": err.category,
                        "status_code": err.status_code,
                        "message": _redact(str(err), self.pool.secrets())[:500],
                        "latency_ms": round(elapsed, 1),
                    }
                )
                self.pool.mark_failure(key_index, err)
                if not err.rotate:
                    err.response_meta = {**err.response_meta, "attempts": attempts}
                    raise err
                continue

        if last_error is not None:
            last_error.response_meta = {**last_error.response_meta, "attempts": attempts}
            raise last_error
        raise GenerationError(
            "All Gemini key attempts failed.",
            category="keys_exhausted",
            response_meta={"attempts": attempts},
        )


# --------------------------------------------------------------------------- #
# Output / checkpoint helpers
# --------------------------------------------------------------------------- #
def _load_existing_jsonl(path: Path) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, int]]:
    latest: Dict[str, Dict[str, Any]] = {}
    counts: Dict[str, int] = {}
    if not path.exists():
        return latest, counts
    with path.open("r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                record = json.loads(stripped)
            except json.JSONDecodeError:
                log.warning("Ignoring corrupt JSONL line %s in %s", line_no, path)
                continue
            qid = str(record.get("question_id") or "").strip()
            if not qid:
                continue
            latest[qid] = record
            counts[qid] = counts.get(qid, 0) + 1
    return latest, counts


def _summary_row(record: Dict[str, Any]) -> Dict[str, Any]:
    retrieval = record.get("retrieval") or {}
    evidence = retrieval.get("evidence") or []
    generation = record.get("generation") or {}
    citation_validation = record.get("citation_validation") or {}
    timings = record.get("timings") or {}
    input_row = record.get("input_row") or {}
    evidence_items = [e for e in evidence if isinstance(e, dict)]
    citations = record.get("citations") or []

    return {
        "processed_at": record.get("processed_at"),
        "run_id": record.get("run_id"),
        "question_id": record.get("question_id"),
        "question": record.get("question"),
        "active_withdrawn": input_row.get("Active_Withdrawn", ""),
        "difficulty_level": input_row.get("Difficulty_Level", ""),
        "content_type": input_row.get("Content_Type", ""),
        "expected_answer_type": input_row.get("Expected_Answer_Type", ""),
        "generation_status": record.get("generation_status"),
        "answer_status": record.get("answer_status"),
        "answer": record.get("answer") or "",
        "citations_provided": citation_validation.get("provided", 0),
        "citations_valid": citation_validation.get("valid", 0),
        "citations_all_valid": citation_validation.get("all_valid"),
        "citations": "; ".join(
            "{}|{}|{}".format(
                c.get("resolved", {}).get("circular_id") if c.get("resolved") else "",
                c.get("resolved", {}).get("reference") if c.get("resolved") else "",
                c.get("resolved", {}).get("chunk_id") if c.get("resolved") else "",
            )
            for c in citations
            if isinstance(c, dict)
        ),
        "retrieved_circular_ids": ";".join(
            str(e.get("circular_id") or "") for e in evidence_items
        ),
        "retrieved_chunk_ids": ";".join(
            str(e.get("chunk_id") or "") for e in evidence_items
        ),
        "evidence_count": len(evidence_items),
        "retrieval_scope": retrieval.get("scope"),
        "retrieval_found": retrieval.get("found"),
        "retrieval_confidence": retrieval.get("confidence"),
        "retrieval_strength": retrieval.get("strength"),
        "model": generation.get("model"),
        "key_alias": generation.get("key_alias"),
        "retrieval_ms": timings.get("retrieval_ms"),
        "generation_ms": timings.get("generation_ms"),
        "total_ms": timings.get("total_ms"),
        "failure_stage": record.get("failure_stage"),
        "error": record.get("error") or "",
    }


SUMMARY_COLUMNS = [
    "processed_at",
    "run_id",
    "question_id",
    "question",
    "active_withdrawn",
    "difficulty_level",
    "content_type",
    "expected_answer_type",
    "generation_status",
    "answer_status",
    "answer",
    "citations_provided",
    "citations_valid",
    "citations_all_valid",
    "citations",
    "retrieved_circular_ids",
    "retrieved_chunk_ids",
    "evidence_count",
    "retrieval_scope",
    "retrieval_found",
    "retrieval_confidence",
    "retrieval_strength",
    "model",
    "key_alias",
    "retrieval_ms",
    "generation_ms",
    "total_ms",
    "failure_stage",
    "error",
]


def _append_jsonl(path: Path, record: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, default=str) + "\n"
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(line)
        handle.flush()
        try:
            os.fsync(handle.fileno())
        except OSError:
            pass


def _summary_path(jsonl_path: Path) -> Path:
    return jsonl_path.with_name(jsonl_path.stem + "_summary.csv")


def _ensure_summary_file(
    summary_path: Path,
    existing_latest: Dict[str, Dict[str, Any]],
) -> None:
    if summary_path.exists():
        return
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    with summary_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SUMMARY_COLUMNS)
        writer.writeheader()
        for record in existing_latest.values():
            writer.writerow(_summary_row(record))


def _append_summary(summary_path: Path, record: Dict[str, Any]) -> None:
    _ensure_summary_file(summary_path, {})
    with summary_path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SUMMARY_COLUMNS)
        writer.writerow(_summary_row(record))


# --------------------------------------------------------------------------- #
# Main processing
# --------------------------------------------------------------------------- #
def _build_retrieval_config(top_k: Optional[int]) -> RetrievalConfig:
    if top_k is None:
        return RetrievalConfig()
    # RetrievalConfig is frozen; construct with only final_k overridden while
    # keeping all other defaults/env settings unchanged.
    import dataclasses

    return dataclasses.replace(RetrievalConfig(), final_k=top_k)


def _retrieval_config_snapshot(cfg: RetrievalConfig, rerank: bool) -> Dict[str, Any]:
    return {
        "scope": "ACTIVE",
        "final_k": cfg.final_k,
        "max_per_circular": cfg.max_per_circular,
        "rerank_enabled": bool(rerank and cfg.rerank_enabled),
        "rerank_model": cfg.rerank_model,
        "rerank_candidates": cfg.rerank_candidates,
        "rerank_max_chars": cfg.rerank_max_chars,
        "candidate_max_per_circular": cfg.candidate_max_per_circular,
        "min_rerank_score": cfg.min_rerank_score,
        "strong_rerank_score": cfg.strong_rerank_score,
        "min_vector_score": cfg.min_vector_score,
        "vector_k": cfg.vector_k,
        "fts_k": cfg.fts_k,
        "rrf_k": cfg.rrf_k,
    }


def _build_record_base(
    *,
    run_id: str,
    input_path: Path,
    row_number: int,
    qid: str,
    question: str,
    input_row: Dict[str, str],
    attempt_number: int,
    model: str,
    temperature: float,
    max_output_tokens: int,
    retrieval_cfg_snapshot: Dict[str, Any],
    table_enrichment_enabled: bool,
) -> Dict[str, Any]:
    return {
        "schema_version": RECORD_SCHEMA_VERSION,
        "prompt_version": PROMPT_VERSION,
        "run_id": run_id,
        "processed_at": _utc_now(),
        "attempt_number": attempt_number,
        "input_file": str(input_path),
        "input_row_number": row_number,
        "question_id": qid,
        "question": question,
        "input_row": input_row,
        "config": {
            "provider": "gemini",
            "model": model,
            "temperature": temperature,
            "max_output_tokens": max_output_tokens,
            "response_mime_type": "application/json",
            "prompt_version": PROMPT_VERSION,
            "retrieval": retrieval_cfg_snapshot,
            "table_enrichment_enabled": table_enrichment_enabled,
        },
        "generation_status": None,
        "answer_status": None,
        "answer": None,
        "citations": [],
        "citation_validation": {},
        "failure_stage": None,
        "error": None,
        "retrieval": None,
        "context": None,
        "table_enrichments": [],
        "generation": None,
        "timings": {},
    }


def _process_one(
    *,
    engine: RetrievalEngine,
    generator: GeminiAnswerGenerator,
    input_path: Path,
    row_number: int,
    qid: str,
    question: str,
    input_row: Dict[str, str],
    attempt_number: int,
    run_id: str,
    model: str,
    temperature: float,
    max_output_tokens: int,
    top_k: Optional[int],
    use_rerank: bool,
    table_enrichment_enabled: bool,
) -> Dict[str, Any]:
    t_start = time.perf_counter()
    record = _build_record_base(
        run_id=run_id,
        input_path=input_path,
        row_number=row_number,
        qid=qid,
        question=question,
        input_row=input_row,
        attempt_number=attempt_number,
        model=model,
        temperature=temperature,
        max_output_tokens=max_output_tokens,
        retrieval_cfg_snapshot=_retrieval_config_snapshot(engine.cfg, use_rerank),
        table_enrichment_enabled=table_enrichment_enabled,
    )

    # 1) Local retrieval (ACTIVE-only, local reranker). Any failure here is
    # isolated to this question.
    retrieval_started = time.perf_counter()
    try:
        result = engine.retrieve(
            question,
            final_k=top_k,
            rerank=use_rerank,
        )
        retrieval_ms = (time.perf_counter() - retrieval_started) * 1000.0
    except Exception as exc:  # noqa: BLE001
        retrieval_ms = (time.perf_counter() - retrieval_started) * 1000.0
        record.update(
            {
                "generation_status": "failed",
                "answer_status": "error",
                "failure_stage": "retrieval",
                "error": f"{type(exc).__name__}: {exc}",
                "timings": {
                    "retrieval_ms": round(retrieval_ms, 1),
                    "generation_ms": 0.0,
                    "total_ms": round((time.perf_counter() - t_start) * 1000.0, 1),
                },
            }
        )
        return record

    # Do not accidentally answer from anything outside the ACTIVE scope.
    result_scope = str(result.get("scope") or "").upper()
    if result_scope and result_scope != "ACTIVE":
        record.update(
            {
                "retrieval": result,
                "generation_status": "failed",
                "answer_status": "error",
                "failure_stage": "retrieval_scope",
                "error": f"Retrieval returned non-ACTIVE scope: {result_scope!r}",
                "timings": {
                    "retrieval_ms": round(retrieval_ms, 1),
                    "generation_ms": 0.0,
                    "total_ms": round((time.perf_counter() - t_start) * 1000.0, 1),
                },
            }
        )
        return record

    record["retrieval"] = result

    # 2) Optional table-body enrichment + exact context sent to the model.
    try:
        enriched_result, enrichments = _enrich_evidence_tables(
            engine.conn, result, enabled=table_enrichment_enabled
        )
        context = format_context(enriched_result) if enriched_result.get("evidence") else ""
    except Exception as exc:  # noqa: BLE001
        record.update(
            {
                "generation_status": "failed",
                "answer_status": "error",
                "failure_stage": "context_preparation",
                "error": f"{type(exc).__name__}: {exc}",
                "timings": {
                    "retrieval_ms": round(retrieval_ms, 1),
                    "generation_ms": 0.0,
                    "total_ms": round((time.perf_counter() - t_start) * 1000.0, 1),
                },
            }
        )
        return record

    record["table_enrichments"] = enrichments
    record["context"] = context
    record["context_meta"] = {
        "chars": len(context),
        "sha256": _sha256(context),
        "evidence_count": len(result.get("evidence") or []),
        "evidence_scope": result.get("scope"),
        "table_enrichments_added": sum(1 for e in enrichments if e.get("added")),
    }

    user_prompt = (
        "Question:\n"
        f"{question}\n\n"
        "ACTIVE RBI CIRCULAR EVIDENCE:\n"
        f"{context if context else '(no evidence retrieved)'}\n\n"
        "Return the JSON object only."
    )
    record["prompt"] = {
        "system": SYSTEM_PROMPT,
        "user": user_prompt,
        "system_sha256": _sha256(SYSTEM_PROMPT),
        "user_sha256": _sha256(user_prompt),
    }

    # If retrieval is empty, still call the model? No: a refusal from retrieval
    # is already a valid answer; skip API spend and save an explicit refusal.
    if not result.get("evidence"):
        record.update(
            {
                "generation_status": "completed",
                "answer_status": "insufficient_evidence",
                "answer": "No relevant ACTIVE RBI circular evidence was retrieved for this question, so I cannot answer it from the active corpus.",
                "citations": [],
                "citation_validation": {
                    "provided": 0,
                    "valid": 0,
                    "invalid": 0,
                    "has_citations": False,
                    "all_valid": True,
                    "answered_without_citations": False,
                },
                "generation": {
                    "provider": "gemini",
                    "model": model,
                    "skipped_api_call": True,
                    "reason": "no evidence returned by retrieval",
                },
                "timings": {
                    "retrieval_ms": round(retrieval_ms, 1),
                    "generation_ms": 0.0,
                    "total_ms": round((time.perf_counter() - t_start) * 1000.0, 1),
                },
            }
        )
        return record

    # 3) Gemini generation with key rotation.
    generation_started = time.perf_counter()
    try:
        generated = generator.generate(
            system_prompt=SYSTEM_PROMPT,
            user_prompt=user_prompt,
        )
        generation_ms = (time.perf_counter() - generation_started) * 1000.0
        citations_validated, citation_summary = _validate_citations(
            generated.get("citations") or [],
            result.get("evidence") or [],
        )
        citation_summary["answered_without_citations"] = (
            generated["answer_status"] == "answered" and not citation_summary["has_citations"]
        )
        record.update(
            {
                "generation_status": "completed",
                "answer_status": generated["answer_status"],
                "answer": generated["answer"],
                "citations": citations_validated,
                "citation_validation": citation_summary,
                "generation": {
                    "provider": "gemini",
                    "model": model,
                    "model_version": generated.get("response_meta", {}).get("model_version"),
                    "prompt_version": PROMPT_VERSION,
                    "prompt_sha256": record["prompt"]["user_sha256"],
                    "temperature": temperature,
                    "max_output_tokens": max_output_tokens,
                    "response_mime_type": "application/json",
                    "raw_text": generated.get("raw_text"),
                    "parsed": generated.get("parsed"),
                    "response_meta": generated.get("response_meta"),
                    "usage": generated.get("response_meta", {}).get("usage") or {},
                    "key_alias": generated.get("key_alias"),
                    "key_pool": generated.get("key_pool"),
                    "attempts": generated.get("attempts") or [],
                    "latency_ms": round(generation_ms, 1),
                },
                "timings": {
                    "retrieval_ms": round(retrieval_ms, 1),
                    "generation_ms": round(generation_ms, 1),
                    "total_ms": round((time.perf_counter() - t_start) * 1000.0, 1),
                },
            }
        )
    except GenerationError as exc:
        generation_ms = (time.perf_counter() - generation_started) * 1000.0
        blocked = exc.category == "blocked"
        record.update(
            {
                "generation_status": "blocked" if blocked else "failed",
                "answer_status": "blocked" if blocked else "error",
                "failure_stage": "generation",
                "error": _redact(str(exc), generator.pool.secrets()),
                "generation": {
                    "provider": "gemini",
                    "model": model,
                    "prompt_version": PROMPT_VERSION,
                    "prompt_sha256": record["prompt"]["user_sha256"],
                    "temperature": temperature,
                    "max_output_tokens": max_output_tokens,
                    "error_category": exc.category,
                    "status_code": exc.status_code,
                    "attempts": (exc.response_meta or {}).get("attempts", []),
                    "raw_text": exc.raw_text,
                    "response_meta": exc.response_meta,
                    "key_pool": generator.pool.snapshot(),
                },
                "timings": {
                    "retrieval_ms": round(retrieval_ms, 1),
                    "generation_ms": round(generation_ms, 1),
                    "total_ms": round((time.perf_counter() - t_start) * 1000.0, 1),
                },
            }
        )
    except Exception as exc:  # noqa: BLE001
        generation_ms = (time.perf_counter() - generation_started) * 1000.0
        record.update(
            {
                "generation_status": "failed",
                "answer_status": "error",
                "failure_stage": "generation",
                "error": _redact(
                    f"{type(exc).__name__}: {exc}", generator.pool.secrets()
                ),
                "timings": {
                    "retrieval_ms": round(retrieval_ms, 1),
                    "generation_ms": round(generation_ms, 1),
                    "total_ms": round((time.perf_counter() - t_start) * 1000.0, 1),
                },
            }
        )
    return record


def _print_record_summary(record: Dict[str, Any], index: int, total: int) -> None:
    qid = record.get("question_id", "?")
    status = record.get("generation_status", "?")
    answer_status = record.get("answer_status", "?")
    timings = record.get("timings") or {}
    retrieval = record.get("retrieval") or {}
    cap = retrieval.get("confidence")
    cap_text = f"{float(cap):.3f}" if isinstance(cap, (int, float)) else "n/a"
    error = record.get("error")
    if error:
        detail = f" | error={str(error)[:120]}"
    else:
        detail = ""
    print(
        f"[{index}/{total}] {qid} | status={status} | answer_status={answer_status} | "
        f"evidence={len(retrieval.get('evidence') or [])} | top_score={cap_text} | "
        f"total_ms={timings.get('total_ms', 'n/a')}{detail}",
        flush=True,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Generate grounded Gemini answers from ACTIVE RBI circular evidence "
            "using local retrieval + reranker, saving every question's full "
            "response sequentially to JSONL (and summary CSV)."
        )
    )
    parser.add_argument(
        "--input",
        default=str(DEFAULT_INPUT),
        help=f"Question CSV (default: {DEFAULT_INPUT})",
    )
    parser.add_argument(
        "--output",
        default=None,
        help=(
            "Detailed JSONL output path (default: "
            "data/processed/answer_generation/<model>_answers.jsonl)"
        ),
    )
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL,
        help=f"Gemini model ID (default: {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--temperature", type=float, default=0.0, help="Generation temperature (default 0.0)"
    )
    parser.add_argument(
        "--max-output-tokens",
        type=int,
        default=4096,
        help="Max Gemini output tokens per answer (default 4096)",
    )
    parser.add_argument(
        "--top-k",
        type=int,
        default=None,
        help="Evidence chunks returned by retrieval (default: RetrievalConfig.final_k = 6)",
    )
    parser.add_argument(
        "--no-rerank",
        action="store_true",
        help="Disable the local reranker (not recommended for the first comparison run)",
    )
    parser.add_argument(
        "--no-table-enrichment",
        action="store_true",
        help="Do not append circular_tables markdown for table markers in evidence",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Process at most N not-yet-completed questions this invocation (0 = all)",
    )
    parser.add_argument(
        "--start-id",
        default=None,
        help="Start at this Question_ID (inclusive); useful for targeted smoke tests",
    )
    parser.add_argument(
        "--active-only",
        action="store_true",
        help="Only process rows with Active_Withdrawn == 'Active'",
    )
    parser.add_argument(
        "--skip-failed",
        action="store_true",
        help=(
            "On resume, skip previous failed rows too. By default failed rows "
            "are retried while completed/blocked rows are skipped."
        ),
    )
    parser.add_argument(
        "--max-consecutive-failures",
        type=int,
        default=5,
        help=(
            "Stop the run after this many consecutive failed questions to avoid "
            "burning through the whole CSV during an outage (0 disables; default 5)"
        ),
    )
    parser.add_argument(
        "--key-cooldown-seconds",
        type=float,
        default=60.0,
        help="Base cooldown for rate-limited/transient Gemini keys (default 60)",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable INFO-level logs",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(levelname)s | %(message)s",
    )
    for name in ("pipeline.embeddings", "retrieval.reranker", "retrieval", "httpx"):
        logging.getLogger(name).setLevel(logging.WARNING)

    input_path = Path(args.input)
    rows = _load_input_rows(input_path)

    model = args.model.strip() or DEFAULT_MODEL
    if args.output:
        output_path = Path(args.output)
    else:
        output_path = DEFAULT_OUTPUT_DIR / f"{_slug(model)}_answers.jsonl"
    summary_path = _summary_path(output_path)

    existing_latest, existing_counts = _load_existing_jsonl(output_path)
    _ensure_summary_file(summary_path, existing_latest)

    # Apply optional row selection.
    if args.start_id:
        start_at = None
        for pos, (_, qid, _, _) in enumerate(rows):
            if qid == args.start_id:
                start_at = pos
                break
        if start_at is None:
            print(f"Error: --start-id {args.start_id!r} not found in input.", file=sys.stderr)
            return 2
        rows = rows[start_at:]

    if args.active_only:
        rows = [
            item
            for item in rows
            if (item[2].get("Active_Withdrawn") or "").strip().lower() == "active"
        ]

    # Decide which rows still need work. Completed and blocked rows are skipped;
    # failed rows are retried by default (unless --skip-failed).
    pending: List[Tuple[int, str, Dict[str, str], str]] = []
    skipped = 0
    for item in rows:
        _, qid, _, _ = item
        previous = existing_latest.get(qid)
        if previous is not None:
            prev_status = str(previous.get("generation_status") or "")
            if prev_status in ("completed", "blocked"):
                skipped += 1
                continue
            if prev_status == "failed" and args.skip_failed:
                skipped += 1
                continue
        pending.append(item)

    if args.limit and args.limit > 0:
        pending = pending[: args.limit]

    print(f"Input            : {input_path}")
    print(f"Output JSONL     : {output_path}")
    print(f"Output summary   : {summary_path}")
    print(f"Model            : {model}")
    print(f"Total CSV rows   : {len(rows)} selected")
    print(f"Already skipped  : {skipped}")
    print(f"Pending this run : {len(pending)}")
    print(
        "Retrieval        : local BGE-M3 + "
        + ("no reranker" if args.no_rerank else "local reranker")
    )
    print(
        "Table enrichment : "
        + ("off" if args.no_table_enrichment else "on (same-doc ACTIVE tables only)")
    )

    if not pending:
        print("Nothing pending. All selected questions are already completed.")
        return 0

    keys = _load_gemini_keys()
    if not keys:
        print(
            "Error: no Gemini API keys found. Set GEMINI_KEYS (comma-separated) "
            "in .env or the environment.",
            file=sys.stderr,
        )
        return 2

    try:
        pool = GeminiKeyPool(keys, cooldown_seconds=args.key_cooldown_seconds)
        generator = GeminiAnswerGenerator(
            pool,
            model=model,
            temperature=args.temperature,
            max_output_tokens=args.max_output_tokens,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"Error initializing Gemini generator: {exc}", file=sys.stderr)
        return 2

    print(f"Gemini keys      : {len(pool)} configured (values hidden)")
    print("Loading local retrieval models (cold start can take ~40-60s)...", flush=True)

    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid.uuid4().hex[:8]
    try:
        engine = RetrievalEngine(_build_retrieval_config(args.top_k))
    except Exception as exc:  # noqa: BLE001
        print(f"Error initializing retrieval engine: {exc}", file=sys.stderr)
        return 2

    processed = 0
    completed = 0
    failed_count = 0
    blocked_count = 0
    consecutive_failures = 0
    stopped_early = False

    try:
        for index, (row_number, qid, row, question) in enumerate(pending, start=1):
            attempt_number = existing_counts.get(qid, 0) + 1
            record = _process_one(
                engine=engine,
                generator=generator,
                input_path=input_path,
                row_number=row_number,
                qid=qid,
                question=question,
                input_row=row,
                attempt_number=attempt_number,
                run_id=run_id,
                model=model,
                temperature=args.temperature,
                max_output_tokens=args.max_output_tokens,
                top_k=args.top_k,
                use_rerank=not args.no_rerank,
                table_enrichment_enabled=not args.no_table_enrichment,
            )
            _append_jsonl(output_path, record)
            _append_summary(summary_path, record)
            processed += 1
            existing_latest[qid] = record
            existing_counts[qid] = attempt_number
            status = record.get("generation_status")
            if status == "completed":
                completed += 1
                consecutive_failures = 0
            elif status == "blocked":
                blocked_count += 1
                consecutive_failures = 0
            else:
                failed_count += 1
                consecutive_failures += 1
            _print_record_summary(record, index, len(pending))
            if (
                args.max_consecutive_failures > 0
                and consecutive_failures >= args.max_consecutive_failures
            ):
                print(
                    f"Stopping early: {consecutive_failures} consecutive failed "
                    "questions. Remaining questions stay pending for resume.",
                    file=sys.stderr,
                )
                stopped_early = True
                break
    finally:
        engine.close()

    print("\nRun summary")
    print(f"  Run ID              : {run_id}")
    print(f"  Processed           : {processed}")
    print(f"  Completed           : {completed}")
    print(f"  Failed              : {failed_count}")
    print(f"  Blocked             : {blocked_count}")
    print(f"  Gemini key pool     : {pool.snapshot()}")
    print(f"  JSONL               : {output_path}")
    print(f"  Summary CSV         : {summary_path}")
    if stopped_early:
        return 1
    if failed_count and not completed:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
