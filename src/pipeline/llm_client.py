"""
LLM client with API-key rotation (ported from
experiments/circular_13730/method_4_unified_vlm_api.py + key_manager.py).

Responsibilities
----------------
* Round-robin over GEMINI_KEYS; on exhaustion/failure fall back to
  OpenRouter API_KEYS.
* Vision transcription (image -> Markdown + LaTeX).
* Text helpers (table normalisation / summaries).
* Embedding generation (Gemini embedding model).

No secrets are ever written to logs or outputs.
"""

from __future__ import annotations

import base64
import json
import logging
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import requests

try:
    from google import genai
    from google.genai import types as genai_types
    _GENAI_OK = True
except Exception:  # pragma: no cover - optional dependency
    _GENAI_OK = False

log = logging.getLogger("pipeline.llm")


class KeyRotator:
    """Thread-safe-ish rotation across Gemini keys then OpenRouter keys."""

    def __init__(self, gemini_keys: List[str], openrouter_keys: List[str], logger: Optional[logging.Logger] = None):
        self._gemini = list(gemini_keys)
        self._openrouter = list(openrouter_keys)
        self._g_idx = 0
        self._or_idx = 0
        self._logger = logger or log
        self.telemetry = {"gemini_requests": 0, "openrouter_requests": 0, "errors": 0}

    @property
    def available(self) -> bool:
        return bool(self._gemini or self._openrouter)

    def _next_gemini(self) -> Optional[str]:
        if not self._gemini:
            return None
        key = self._gemini[self._g_idx % len(self._gemini)]
        self._g_idx += 1
        return key

    def _next_openrouter(self) -> Optional[str]:
        if not self._openrouter:
            return None
        key = self._openrouter[self._or_idx % len(self._openrouter)]
        self._or_idx += 1
        return key

    def execute(
        self,
        gemini_fn: Callable[[str], Any],
        openrouter_fn: Optional[Callable[[str], Any]] = None,
    ) -> Any:
        """Try every Gemini key, then every OpenRouter key, then raise."""
        last_exc: Optional[Exception] = None
        for _ in range(max(1, len(self._gemini))):
            key = self._next_gemini()
            if not key:
                break
            try:
                self.telemetry["gemini_requests"] += 1
                return gemini_fn(key)
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                self.telemetry["errors"] += 1
                self._logger.warning("Gemini key failed (%s); rotating.", type(exc).__name__)
        if openrouter_fn:
            for _ in range(max(1, len(self._openrouter))):
                key = self._next_openrouter()
                if not key:
                    break
                try:
                    self.telemetry["openrouter_requests"] += 1
                    return openrouter_fn(key)
                except Exception as exc:  # noqa: BLE001
                    last_exc = exc
                    self.telemetry["errors"] += 1
                    self._logger.warning("OpenRouter key failed (%s); rotating.", type(exc).__name__)
        if last_exc:
            raise last_exc
        raise RuntimeError("No LLM API keys configured.")


# --------------------------------------------------------------------------- #
# Vision transcription
# --------------------------------------------------------------------------- #
IMAGE_PROMPT = """You are an expert regulatory document parser for Reserve Bank of India (RBI) circulars.
Transcribe ONLY what appears inside the image cleanly into structured JSON.

Surrounding circular context (reference only; DO NOT repeat surrounding text):
- Preceding text: "{preceding}"
- Following text: "{following}"

Strict rules:
1. PLAIN TEXT: transcribe verbatim, preserving numbering (a), (b), (i), (ii).
2. FORMULAS: convert equations to valid LaTeX wrapped in $$ ... $$ (block) or $ ... $ (inline).
   Preserve Greek letters, subscripts, superscripts, summations and absolute bars.
   Never use a raw pipe inside LaTeX (use \\lvert / \\rvert).
3. TABLES: output a standard Markdown table AND a structured table_json.
4. FIDELITY: never summarise or invent numbers.

Return strict JSON with keys:
- "content_type": one of ["plain_text","standalone_formula","mixed_text_and_formulas","table","table_with_formulas"]
- "markdown_latex": string
- "table_json": object or null
"""


def _strip_json(text: str) -> Dict[str, Any]:
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[1] if "\n" in cleaned else cleaned[3:]
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3]
    try:
        obj = json.loads(cleaned.strip())
    except Exception:  # noqa: BLE001
        return {"content_type": "raw_text", "markdown_latex": cleaned, "table_json": None}
    if isinstance(obj, list):
        obj = obj[0] if obj and isinstance(obj[0], dict) else {"markdown_latex": str(obj)}
    return obj if isinstance(obj, dict) else {"markdown_latex": str(obj)}


class LLMClient:
    def __init__(self, gemini_keys: List[str], openrouter_keys: List[str], vlm_model: str, logger: Optional[logging.Logger] = None):
        self.rotator = KeyRotator(gemini_keys, openrouter_keys, logger)
        self.vlm_model = vlm_model

    # -- Gemini ------------------------------------------------------------- #
    def _gemini_image(self, api_key: str, img_path: Path, prompt: str) -> Dict[str, Any]:
        if not _GENAI_OK:
            raise RuntimeError("google-genai not installed")
        from PIL import Image
        client = genai.Client(api_key=api_key)
        with Image.open(img_path) as img:
            resp = client.models.generate_content(
                model=self.vlm_model,
                contents=[img, prompt],
                config=genai_types.GenerateContentConfig(
                    temperature=0.0, response_mime_type="application/json"
                ),
            )
        return _strip_json(getattr(resp, "text", "") or "")

    # -- OpenRouter failover ------------------------------------------------ #
    def _openrouter_image(self, api_key: str, img_path: Path, prompt: str) -> Dict[str, Any]:
        b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
        resp = requests.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": "google/gemini-2.5-flash",
                "temperature": 0.0,
                "response_format": {"type": "json_object"},
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                        ],
                    }
                ],
            },
            timeout=90,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
        return _strip_json(resp.json()["choices"][0]["message"]["content"])

    def describe_image(self, img_path: Path, preceding: str, following: str) -> Dict[str, Any]:
        prompt = IMAGE_PROMPT.format(
            preceding=(preceding or "")[:240].replace('"', "'"),
            following=(following or "")[:240].replace('"', "'"),
        )
        return self.rotator.execute(
            gemini_fn=lambda k: self._gemini_image(k, img_path, prompt),
            openrouter_fn=lambda k: self._openrouter_image(k, img_path, prompt),
        )

    # -- Embeddings --------------------------------------------------------- #
    def embed_texts(self, texts: List[str]) -> List[List[float]]:
        """Returns one vector per input text (Gemini embedding model)."""
        if not _GENAI_OK:
            raise RuntimeError("google-genai not installed")

        def _gemini(api_key: str) -> List[List[float]]:
            client = genai.Client(api_key=api_key)
            resp = client.models.embed_content(
                model=self.embed_model,
                contents=texts,
                config=genai_types.EmbedContentConfig(output_dimensionality=self.embed_dim),
            )
            return [list(e.values) for e in resp.embeddings]

        def _openrouter(api_key: str) -> List[List[float]]:
            resp = requests.post(
                "https://openrouter.ai/api/v1/embeddings",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={"model": "google/text-embedding-004", "input": texts},
                timeout=90,
            )
            if resp.status_code != 200:
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
            return [d["embedding"] for d in resp.json()["data"]]

        out = self.rotator.execute(gemini_fn=_gemini, openrouter_fn=_openrouter)
        return out

    # Only the explicit remote fallback uses these; local BGE-M3 bypasses them.
    # The embeddings module overrides both before any remote call.
    embed_model: str = "gemini-embedding-001"
    embed_dim: int = 768
