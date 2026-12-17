"""
========================================================================================
MODULAR AGENT ROUTER (VISION & COMPLEX TABLE INTERFACE)
File: src/preprocessing/agent_router.py
========================================================================================
PURPOSE:
Provides a clean, pluggable boundary for AI Agent enrichment on:
1. Real informational images (diagrams, flowcharts, formula images) -> Vision Agent
2. Complex merged tables (rowspan/colspan > 1) -> Table Reasoning Agent

If LLM credentials are not configured in .env, runs cleanly in deterministic/offline
context mode so the rest of the pipeline runs and persists without errors.
"""

import base64
from pathlib import Path
from typing import Any, Dict, Optional

import requests

from .config import AgentConfig


class AgentRouter:
    """Routes visual/complex-table tasks to configured LLM Agents or offline fallbacks."""

    def __init__(self, config: Optional[AgentConfig] = None):
        self.config = config or AgentConfig()

    def describe_image(
        self,
        image_path: Path,
        circular_title: str,
        preceding_text: str,
        following_text: str,
        alt_text: str = "",
    ) -> Dict[str, Any]:
        """Generates a faithful description/transcription for an extracted diagram or formula."""
        if not self.config.is_enabled:
            hint = f"Alt: '{alt_text}'. " if alt_text else ""
            return {
                "agent_status": "OFFLINE_CONTEXT_ONLY",
                "image_category": "regulatory_visual_or_formula",
                "description": (
                    f"{hint}Visual element inside '{circular_title}'. "
                    f"Appears immediately after: \"{preceding_text[:180]}\" "
                    f"and before: \"{following_text[:180]}\"."
                ),
            }

        prompt = (
            f"You are analyzing an official Reserve Bank of India (RBI) circular titled: '{circular_title}'.\n"
            f"Text immediately BEFORE this image: \"{preceding_text[:300]}\"\n"
            f"Text immediately AFTER this image: \"{following_text[:300]}\"\n\n"
            "Instructions:\n"
            "1. Classify the image as one of: [formula, flowchart, diagram, scanned_table, decorative_seal].\n"
            "2. If it is a formula, write the exact mathematical equation cleanly (e.g. CRAR = Eligible Capital / RWAs).\n"
            "3. If it is a flowchart/diagram/table, transcribe every label, node, number, and relationship accurately.\n"
            "Respond strictly as JSON with keys: image_category, description."
        )

        raw = self._call_vision_llm(image_path, prompt)
        return raw or {
            "agent_status": "AGENT_FALLBACK",
            "image_category": "regulatory_visual",
            "description": f"Visual element following \"{preceding_text[:150]}\"",
        }

    def summarize_complex_table(
        self,
        table_html: str,
        unfolded_markdown: str,
        circular_title: str,
    ) -> Dict[str, Any]:
        """Produces an executive natural-language summary for a complex merged table."""
        if not self.config.is_enabled:
            return {
                "agent_status": "OFFLINE_DETERMINISTIC_UNFOLD",
                "summary": (
                    f"Structured regulatory table extracted from '{circular_title}' "
                    "with merged cell spans unfolded cleanly into grid columns."
                ),
            }

        prompt = (
            f"You are analyzing a regulatory table from RBI circular '{circular_title}'.\n"
            "Do NOT omit or modify any percentages, dates, rupee figures, or thresholds.\n"
            f"Unfolded table:\n{unfolded_markdown[:4000]}\n\n"
            "Write a concise 2-3 sentence summary explaining what this table governs and key rules/columns."
        )
        text = self._call_text_llm(prompt)
        return {
            "agent_status": "AGENT_ENRICHED" if text else "OFFLINE_DETERMINISTIC_UNFOLD",
            "summary": text or f"Regulatory table from '{circular_title}'.",
        }

    def _call_vision_llm(self, image_path: Path, prompt: str) -> Optional[Dict[str, Any]]:
        if self.config.provider.lower() != "openai":
            return None
        try:
            b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
            ext = image_path.suffix.lstrip(".").lower() or "jpeg"
            resp = requests.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {self.config.api_key}"},
                json={
                    "model": self.config.model or "gpt-4o-mini",
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": prompt},
                                {"type": "image_url", "image_url": {"url": f"data:image/{ext};base64,{b64}"}},
                            ],
                        }
                    ],
                },
                timeout=45,
            )
            resp.raise_for_status()
            import json

            parsed = json.loads(resp.json()["choices"][0]["message"]["content"])
            parsed["agent_status"] = "AGENT_ENRICHED"
            return parsed
        except Exception:
            return None

    def _call_text_llm(self, prompt: str) -> Optional[str]:
        if self.config.provider.lower() != "openai":
            return None
        try:
            resp = requests.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {self.config.api_key}"},
                json={
                    "model": self.config.model or "gpt-4o-mini",
                    "messages": [{"role": "user", "content": prompt}],
                },
                timeout=30,
            )
            resp.raise_for_status()
            return resp.json()["choices"][0]["message"]["content"].strip()
        except Exception:
            return None
