"""
Answer generation service for the UI.
File: ui/answer_service.py

Wraps the existing read-only retrieval engine and adds answer generation for
two providers:

* ``gemini`` — reuses the Gemini key pool / generator from
  ``run_answer_generation.py`` (no code duplication, no changes to that file).
* ``local``  — calls a local Ollama model (default ``qwen2.5:7b``) over HTTP.

Both providers receive the same grounded prompt and return the same validated
JSON contract (answer + citations). The service never writes to existing
pipeline tables; persistence is handled by ``ui/store.py``.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any, Dict, List, Optional, Sequence

import requests

import run_answer_generation as ag
from src.retrieval.config import RetrievalConfig
from src.retrieval.pipeline import RetrievalEngine, format_context

from .config import (
    ANSWER_MAX_OUTPUT_TOKENS,
    ANSWER_TEMPERATURE,
    ANSWER_TOP_K,
    GEMINI_DEFAULT_MODEL,
    GEMINI_MODELS,
    OLLAMA_ANSWER_MODEL,
    OLLAMA_BASE_URL,
    OLLAMA_EXCLUDE_SUBSTRINGS,
    OLLAMA_KEEP_ALIVE,
    OLLAMA_NUM_CTX,
    OLLAMA_NUM_PREDICT,
    OLLAMA_TIMEOUT_SECONDS,
    TABLE_ENRICHMENT_ENABLED,
)

log = logging.getLogger("ui.answer")

NO_EVIDENCE_ANSWER = (
    "No relevant ACTIVE RBI circular evidence was retrieved for this question, "
    "so I cannot answer it from the active corpus."
)

# JSON Schema for Ollama structured outputs (supported by modern Ollama).
ANSWER_JSON_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "answer_status": {
            "type": "string",
            "enum": ["answered", "insufficient_evidence"],
        },
        "answer": {"type": "string"},
        "citations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "evidence_number": {"type": "integer"},
                    "circular_id": {"type": "string"},
                    "reference": {"type": "string"},
                    "chunk_id": {"type": "string"},
                    "section": {"type": "string"},
                    "quote": {"type": "string"},
                },
                "required": [
                    "evidence_number",
                    "circular_id",
                    "reference",
                    "chunk_id",
                    "section",
                ],
            },
        },
    },
    "required": ["answer_status", "answer", "citations"],
}


class AnswerServiceError(RuntimeError):
    """User-visible failure from retrieval or generation."""

    def __init__(
        self,
        message: str,
        *,
        category: str = "service",
        provider: Optional[str] = None,
        model: Optional[str] = None,
    ):
        super().__init__(message)
        self.category = category
        self.provider = provider
        self.model = model


def _normalize_citation_display(
    validated: Sequence[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """Flattens answer-generation validated citations for easy UI display."""
    out: List[Dict[str, Any]] = []
    for item in validated:
        if not isinstance(item, dict):
            continue
        raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
        resolved = item.get("resolved") if isinstance(item.get("resolved"), dict) else {}
        out.append(
            {
                "valid": bool(item.get("valid", True)),
                "errors": item.get("errors") or [],
                "evidence_number": raw.get("evidence_number")
                if raw.get("evidence_number") is not None
                else resolved.get("evidence_number"),
                "circular_id": raw.get("circular_id") or resolved.get("circular_id"),
                "reference": raw.get("reference") or resolved.get("reference"),
                "chunk_id": raw.get("chunk_id") or resolved.get("chunk_id"),
                "section": raw.get("section") or resolved.get("section"),
                "quote": raw.get("quote"),
            }
        )
    return out


class AnswerService:
    """Thread-safe answer service with lazy retrieval engine initialization."""

    def __init__(self) -> None:
        self._engine: Optional[RetrievalEngine] = None
        self._engine_lock = threading.Lock()
        self._query_lock = threading.Lock()
        self._models_loaded = False
        self._engine_error: Optional[str] = None

        self._gemini_lock = threading.Lock()
        self._gemini_pool: Optional[ag.GeminiKeyPool] = None
        self._gemini_generators: Dict[str, ag.GeminiAnswerGenerator] = {}

        self._local_lock = threading.Lock()

    # ------------------------------------------------------------------ #
    # Retrieval engine lifecycle
    # ------------------------------------------------------------------ #
    def _get_engine(self) -> RetrievalEngine:
        if self._engine is not None:
            return self._engine
        with self._engine_lock:
            if self._engine is not None:
                return self._engine
            try:
                self._engine = RetrievalEngine(RetrievalConfig())
                self._engine_error = None
            except Exception as exc:  # noqa: BLE001
                self._engine_error = f"{type(exc).__name__}: {exc}"
                raise AnswerServiceError(
                    f"Could not initialize retrieval: {exc}",
                    category="retrieval_init",
                ) from exc
        return self._engine

    def warm_up(self) -> None:
        """Loads the local embedding + reranker models in the background."""
        try:
            engine = self._get_engine()
            with self._query_lock:
                engine.embedder.load()
                if engine.reranker is not None:
                    engine.reranker.load()
                self._models_loaded = True
            log.info("Local retrieval models are ready.")
        except Exception as exc:  # noqa: BLE001
            self._engine_error = f"{type(exc).__name__}: {exc}"
            log.warning("Retrieval warm-up failed: %s", exc)

    def status(self) -> Dict[str, Any]:
        return {
            "retrieval_ready": self._engine is not None and self._models_loaded,
            "retrieval_error": self._engine_error,
            "gemini_keys": len(self._gemini_keys()),
            "ollama_base_url": OLLAMA_BASE_URL,
            "recommended_local_model": OLLAMA_ANSWER_MODEL,
        }

    # ------------------------------------------------------------------ #
    # Model discovery
    # ------------------------------------------------------------------ #
    @staticmethod
    def _gemini_keys() -> List[str]:
        try:
            return ag._load_gemini_keys()
        except Exception:  # noqa: BLE001
            return []

    @staticmethod
    def _is_excluded_local_model(name: str) -> bool:
        lower = (name or "").lower()
        return any(token in lower for token in OLLAMA_EXCLUDE_SUBSTRINGS)

    def _ollama_models(self) -> tuple[List[Dict[str, Any]], Optional[str]]:
        """Returns (model entries, error_message) from the local Ollama server."""
        try:
            resp = requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=3)
            if resp.status_code != 200:
                return [], f"Ollama returned HTTP {resp.status_code}"
            payload = resp.json()
        except Exception as exc:  # noqa: BLE001
            return [], f"Ollama is not reachable at {OLLAMA_BASE_URL} ({type(exc).__name__})"

        names: List[str] = []
        for item in payload.get("models") or []:
            name = str(item.get("name") or item.get("model") or "").strip()
            if not name or self._is_excluded_local_model(name):
                continue
            names.append(name)

        recommended = OLLAMA_ANSWER_MODEL
        entries: List[Dict[str, Any]] = []
        seen: set[str] = set()
        server_ok = True
        for name in names:
            if name in seen:
                continue
            seen.add(name)
            entries.append(
                {
                    "id": name,
                    "label": name + (" (recommended)" if name == recommended else ""),
                    "provider": "local",
                    "recommended": name == recommended,
                    "installed": True,
                    "available": server_ok,
                }
            )
        if recommended not in seen:
            entries.append(
                {
                    "id": recommended,
                    "label": f"{recommended} (recommended, not installed)",
                    "provider": "local",
                    "recommended": True,
                    "installed": False,
                    "available": False,
                }
            )
        entries.sort(
            key=lambda m: (
                0 if m.get("recommended") else 1,
                0 if m.get("installed") else 1,
                str(m.get("id", "")).lower(),
            )
        )
        return entries, None

    def list_models(self) -> Dict[str, Any]:
        keys = self._gemini_keys()
        gemini_available = bool(keys)
        gemini = [
            {
                "id": model_id,
                "label": model_id
                + (" (default)" if model_id == GEMINI_DEFAULT_MODEL else ""),
                "provider": "gemini",
                "recommended": model_id == GEMINI_DEFAULT_MODEL,
                "available": gemini_available,
            }
            for model_id in GEMINI_MODELS
        ]
        local, ollama_error = self._ollama_models()
        local_server_ok = ollama_error is None
        if ollama_error:
            for item in local:
                item["available"] = False
        return {
            "gemini": gemini,
            "local": local,
            "gemini_available": gemini_available,
            "gemini_key_count": len(keys),
            "local_available": local_server_ok and any(
                m.get("installed") for m in local
            ),
            "ollama_base_url": OLLAMA_BASE_URL,
            "ollama_error": ollama_error,
            "recommended_local": OLLAMA_ANSWER_MODEL,
            "default": {
                "provider": "gemini" if gemini_available else "local",
                "model": GEMINI_DEFAULT_MODEL
                if gemini_available
                else OLLAMA_ANSWER_MODEL,
            },
        }

    # ------------------------------------------------------------------ #
    # Generation backends
    # ------------------------------------------------------------------ #
    def _generate_with_gemini(
        self, model: str, system_prompt: str, user_prompt: str
    ) -> Dict[str, Any]:
        keys = self._gemini_keys()
        if not keys:
            raise AnswerServiceError(
                "No Gemini API keys configured. Add GEMINI_KEYS to .env or switch "
                "the model selector to a local Ollama model.",
                category="config",
                provider="gemini",
                model=model,
            )
        with self._gemini_lock:
            try:
                if self._gemini_pool is None:
                    self._gemini_pool = ag.GeminiKeyPool(keys, cooldown_seconds=60.0)
                generator = self._gemini_generators.get(model)
                if generator is None:
                    generator = ag.GeminiAnswerGenerator(
                        self._gemini_pool,
                        model=model,
                        temperature=ANSWER_TEMPERATURE,
                        max_output_tokens=ANSWER_MAX_OUTPUT_TOKENS,
                    )
                    self._gemini_generators[model] = generator
                return generator.generate(
                    system_prompt=system_prompt, user_prompt=user_prompt
                )
            except ag.GenerationError as exc:
                secrets = self._gemini_pool.secrets() if self._gemini_pool else []
                raise AnswerServiceError(
                    ag._redact(str(exc), secrets),
                    category=exc.category or "generation",
                    provider="gemini",
                    model=model,
                ) from exc
            except Exception as exc:  # noqa: BLE001
                secrets = self._gemini_pool.secrets() if self._gemini_pool else []
                raise AnswerServiceError(
                    ag._redact(f"{type(exc).__name__}: {exc}", secrets),
                    category="generation",
                    provider="gemini",
                    model=model,
                ) from exc

    def _post_ollama(
        self, payload: Dict[str, Any], *, use_schema: bool
    ) -> requests.Response:
        body = dict(payload)
        body["format"] = ANSWER_JSON_SCHEMA if use_schema else "json"
        return requests.post(
            f"{OLLAMA_BASE_URL}/api/chat",
            json=body,
            timeout=OLLAMA_TIMEOUT_SECONDS,
        )

    def _generate_with_local(
        self, model: str, system_prompt: str, user_prompt: str
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "stream": False,
            "options": {
                "temperature": ANSWER_TEMPERATURE,
                "num_ctx": OLLAMA_NUM_CTX,
                "num_predict": OLLAMA_NUM_PREDICT,
                "seed": 42,
            },
            "keep_alive": OLLAMA_KEEP_ALIVE,
        }

        with self._local_lock:
            try:
                resp = self._post_ollama(payload, use_schema=True)
                # Some Ollama/model combinations reject JSON-schema format;
                # retry once with plain JSON mode before failing.
                if resp.status_code == 400:
                    resp = self._post_ollama(payload, use_schema=False)
            except requests.Timeout as exc:
                raise AnswerServiceError(
                    f"Local model '{model}' timed out after "
                    f"{int(OLLAMA_TIMEOUT_SECONDS)}s. Try a shorter question or "
                    "increase OLLAMA_TIMEOUT_SECONDS.",
                    category="timeout",
                    provider="local",
                    model=model,
                ) from exc
            except requests.RequestException as exc:
                raise AnswerServiceError(
                    f"Could not reach Ollama at {OLLAMA_BASE_URL}. Start Ollama "
                    f"and make sure the model is installed (`ollama pull {model}`). "
                    f"Details: {type(exc).__name__}",
                    category="local_unavailable",
                    provider="local",
                    model=model,
                ) from exc

            if resp.status_code != 200:
                detail = ""
                try:
                    detail = str(resp.json().get("error") or "")[:400]
                except Exception:  # noqa: BLE001
                    detail = (resp.text or "")[:400]
                hint = ""
                if resp.status_code == 404:
                    hint = f" Run `ollama pull {model}` to install the model."
                raise AnswerServiceError(
                    f"Ollama returned HTTP {resp.status_code}: {detail}.{hint}",
                    category="local_error",
                    provider="local",
                    model=model,
                )

            data = resp.json()

        content = ""
        if isinstance(data.get("message"), dict):
            content = str(data["message"].get("content") or "")
        if not content:
            content = str(data.get("response") or "")
        content = content.strip()
        if not content:
            raise AnswerServiceError(
                "Local model returned an empty response.",
                category="empty_response",
                provider="local",
                model=model,
            )

        try:
            parsed = ag._parse_json_object(content)
            answer_status, answer, citations = ag._normalize_answer(parsed)
        except Exception as exc:  # noqa: BLE001
            raise AnswerServiceError(
                f"Local model response was not valid answer JSON: {exc}. "
                f"Raw preview: {content[:300]}",
                category="malformed_response",
                provider="local",
                model=model,
            ) from exc

        def _ms(value: Any) -> Optional[float]:
            try:
                return round(float(value) / 1_000_000.0, 1)
            except (TypeError, ValueError):
                return None

        usage = {
            "prompt_token_count": data.get("prompt_eval_count"),
            "candidates_token_count": data.get("eval_count"),
            "total_token_count": (
                (int(data.get("prompt_eval_count") or 0) + int(data.get("eval_count") or 0))
                if data.get("prompt_eval_count") is not None
                or data.get("eval_count") is not None
                else None
            ),
        }
        meta = {
            "model_version": data.get("model") or model,
            "done_reason": data.get("done_reason"),
            "usage": usage,
            "local_timings_ms": {
                "total": _ms(data.get("total_duration")),
                "load": _ms(data.get("load_duration")),
                "prompt_eval": _ms(data.get("prompt_eval_duration")),
                "eval": _ms(data.get("eval_duration")),
            },
        }
        return {
            "answer_status": answer_status,
            "answer": answer,
            "citations": citations,
            "parsed": parsed,
            "raw_text": content,
            "response_meta": meta,
            "key_alias": None,
            "key_pool": None,
            "attempts": [],
        }

    # ------------------------------------------------------------------ #
    # Main answer flow
    # ------------------------------------------------------------------ #
    def answer(
        self,
        *,
        question: str,
        provider: str,
        model: str,
        top_k: Optional[int] = None,
        use_rerank: bool = True,
    ) -> Dict[str, Any]:
        question = (question or "").strip()
        if not question:
            raise AnswerServiceError("Question is empty.", category="validation")

        provider = (provider or "").strip().lower()
        model = (model or "").strip()
        if provider == "local" and not model:
            model = OLLAMA_ANSWER_MODEL
        if provider == "gemini" and not model:
            model = GEMINI_DEFAULT_MODEL
        if provider not in ("gemini", "local"):
            raise AnswerServiceError(
                f"Unsupported model provider: {provider!r}", category="validation"
            )
        if not model:
            raise AnswerServiceError("Model name is empty.", category="validation")

        if top_k is None or top_k <= 0:
            top_k = ANSWER_TOP_K if ANSWER_TOP_K > 0 else None

        t_start = time.perf_counter()
        engine = self._get_engine()

        # 1) Retrieval + table enrichment (serialized: shared local models + conn)
        with self._query_lock:
            retrieval_started = time.perf_counter()
            try:
                result = engine.retrieve(question, final_k=top_k, rerank=use_rerank)
                scope = str(result.get("scope") or "").upper()
                if scope and scope != "ACTIVE":
                    raise RuntimeError(
                        f"Retrieval returned non-ACTIVE scope: {scope!r}"
                    )
                enriched_result, enrichments = ag._enrich_evidence_tables(
                    engine.conn, result, enabled=TABLE_ENRICHMENT_ENABLED
                )
                context = (
                    format_context(enriched_result)
                    if enriched_result.get("evidence")
                    else ""
                )
            except AnswerServiceError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise AnswerServiceError(
                    f"Retrieval failed: {exc}",
                    category="retrieval",
                    provider=provider,
                    model=model,
                ) from exc
            retrieval_ms = (time.perf_counter() - retrieval_started) * 1000.0
            self._models_loaded = True

        retrieval_meta = {
            "scope": result.get("scope"),
            "found": result.get("found"),
            "confidence": result.get("confidence"),
            "strength": result.get("strength"),
            "warnings": result.get("warnings") or [],
            "keys": result.get("keys") or {},
            "stats": result.get("stats") or {},
            "table_enrichments": enrichments,
        }

        # 2) No evidence -> deterministic refusal without an LLM call.
        if not result.get("evidence"):
            total_ms = round((time.perf_counter() - t_start) * 1000.0, 1)
            return {
                "answer_status": "insufficient_evidence",
                "generation_status": "completed",
                "answer": NO_EVIDENCE_ANSWER,
                "citations": [],
                "citation_validation": {
                    "provided": 0,
                    "valid": 0,
                    "invalid": 0,
                    "has_citations": False,
                    "all_valid": True,
                    "answered_without_citations": False,
                },
                "provider": provider,
                "model": model,
                "evidence": [],
                "retrieval_meta": retrieval_meta,
                "generation_meta": {
                    "provider": provider,
                    "model": model,
                    "skipped_api_call": True,
                    "reason": "no evidence returned by retrieval",
                },
                "timings": {
                    "retrieval_ms": round(retrieval_ms, 1),
                    "generation_ms": 0.0,
                    "total_ms": total_ms,
                },
                "latency_ms": total_ms,
                "error": None,
            }

        user_prompt = (
            "Question:\n"
            f"{question}\n\n"
            "ACTIVE RBI CIRCULAR EVIDENCE:\n"
            f"{context}\n\n"
            "Return the JSON object only."
        )

        # 3) Generate (Gemini or local Ollama).
        generation_started = time.perf_counter()
        if provider == "gemini":
            generated = self._generate_with_gemini(
                model, ag.SYSTEM_PROMPT, user_prompt
            )
        else:
            generated = self._generate_with_local(
                model, ag.SYSTEM_PROMPT, user_prompt
            )
        generation_ms = (time.perf_counter() - generation_started) * 1000.0

        # 4) Validate citations exactly like the batch script.
        validated, citation_summary = ag._validate_citations(
            generated.get("citations") or [],
            result.get("evidence") or [],
        )
        citation_summary["answered_without_citations"] = (
            generated["answer_status"] == "answered"
            and not citation_summary["has_citations"]
        )

        response_meta = generated.get("response_meta") or {}
        generation_meta: Dict[str, Any] = {
            "provider": provider,
            "model": model,
            "model_version": response_meta.get("model_version"),
            "prompt_version": ag.PROMPT_VERSION,
            "temperature": ANSWER_TEMPERATURE,
            "max_output_tokens": ANSWER_MAX_OUTPUT_TOKENS,
            "response_mime_type": "application/json",
            "raw_text": generated.get("raw_text"),
            "parsed": generated.get("parsed"),
            "response_meta": response_meta,
            "usage": response_meta.get("usage") or {},
            "key_alias": generated.get("key_alias"),
            "key_pool": generated.get("key_pool"),
            "attempts": generated.get("attempts") or [],
            "latency_ms": round(generation_ms, 1),
            "skipped_api_call": False,
        }
        if provider == "local":
            generation_meta["local"] = {
                "num_ctx": OLLAMA_NUM_CTX,
                "num_predict": OLLAMA_NUM_PREDICT,
                "base_url": OLLAMA_BASE_URL,
            }

        total_ms = round((time.perf_counter() - t_start) * 1000.0, 1)
        citations_display = _normalize_citation_display(validated)

        return {
            "answer_status": generated["answer_status"],
            "generation_status": "completed",
            "answer": generated["answer"],
            "citations": citations_display,
            "citation_validation": citation_summary,
            "provider": provider,
            "model": model,
            "evidence": result.get("evidence") or [],
            "retrieval_meta": retrieval_meta,
            "generation_meta": generation_meta,
            "timings": {
                "retrieval_ms": round(retrieval_ms, 1),
                "generation_ms": round(generation_ms, 1),
                "total_ms": total_ms,
            },
            "latency_ms": total_ms,
            "error": None,
        }
