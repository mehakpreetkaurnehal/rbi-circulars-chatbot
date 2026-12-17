"""
Image tracking + independent extraction with method fallback.
File: src/pipeline/image_tracking.py

For EVERY image in a circular:
  * assign image_start_image_number / image_end_image_number,
  * process it independently (never mixing with surrounding prose),
  * try the configured methods in order (rapid_latex_ocr -> vlm_gemini ->
    context_only), recording every attempt,
  * mark OK / OFFLINE_ONLY / FAILED with a reason.

The generated Markdown is wrapped with explicit traceability markers::

    <!-- IMAGE_START image_number="3" image_id="..." start="3" end="3" status="OK" -->
    ...original image block...
    > *Extracted content (vlm_gemini):* $$ ... $$
    <!-- IMAGE_END image_number="3" image_id="..." -->

Failed images NEVER contribute extracted text to the surrounding document;
only a short failure note is added so the gap is visible and auditable.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .config import IMAGE, PROJECT_ROOT
from .llm_client import LLMClient

log = logging.getLogger("pipeline.images")

_IMAGE_START_RE = re.compile(r"^<!--\s*IMAGE:\s*(\S+)\s*\|")


@dataclass
class ImageExtraction:
    extraction_id: str
    doc_uid: str
    circular_id: Optional[str]
    image_id: str
    image_number: int
    image_start_image_number: int
    image_end_image_number: int
    source_type: str
    local_path: str
    image_category: str
    method_used: Optional[str]
    methods_attempted: List[Dict[str, Any]] = field(default_factory=list)
    status: str = "FAILED"
    failure_reason: Optional[str] = None
    extracted_text: Optional[str] = None
    anchor_marker: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        import json
        return {
            "extraction_id": self.extraction_id,
            "doc_uid": self.doc_uid,
            "circular_id": self.circular_id,
            "image_id": self.image_id,
            "image_number": self.image_number,
            "image_start_image_number": self.image_start_image_number,
            "image_end_image_number": self.image_end_image_number,
            "source_type": self.source_type,
            "local_path": self.local_path,
            "image_category": self.image_category,
            "method_used": self.method_used,
            "methods_attempted": json.dumps(self.methods_attempted),
            "status": self.status,
            "failure_reason": self.failure_reason,
            "extracted_text": self.extracted_text,
            "anchor_marker": self.anchor_marker,
        }


def _resolve_local(path_str: str) -> Optional[Path]:
    if not path_str:
        return None
    p = Path(path_str)
    if not p.is_absolute():
        p = PROJECT_ROOT / p
    return p if p.is_file() else None


class ImageTracker:
    def __init__(self, llm: Optional[LLMClient]):
        self.llm = llm

    # ------------------------------------------------------------------ #
    # Individual method attempts
    # ------------------------------------------------------------------ #
    def _try_rapid_latex(self, img_path: Path) -> Tuple[bool, str, str]:
        try:
            from rapid_latex_ocr import LatexOCR  # type: ignore
        except Exception:
            return False, "rapid_latex_ocr", "not installed"
        try:
            model = LatexOCR()
            res = model(str(img_path))
            latex = res[0] if isinstance(res, (tuple, list)) else res
            latex = (latex or "").strip()
            if not latex:
                return False, "rapid_latex_ocr", "empty output"
            if latex.count("{") != latex.count("}"):
                return False, "rapid_latex_ocr", "unbalanced braces"
            return True, "rapid_latex_ocr", latex
        except Exception as exc:  # noqa: BLE001
            return False, "rapid_latex_ocr", f"{type(exc).__name__}: {exc}"

    def _try_vlm(self, img_path: Path, preceding: str, following: str) -> Tuple[bool, str, str]:
        if not self.llm or not self.llm.rotator.available:
            return False, "vlm_gemini", "no API keys"
        try:
            parsed = self.llm.describe_image(img_path, preceding, following)
            md = (parsed.get("markdown_latex") or "").strip()
            if not md:
                return False, "vlm_gemini", "empty markdown_latex"
            return True, "vlm_gemini", md
        except Exception as exc:  # noqa: BLE001
            return False, "vlm_gemini", f"{type(exc).__name__}: {str(exc)[:160]}"

    # ------------------------------------------------------------------ #
    # Per-image processing
    # ------------------------------------------------------------------ #
    def process_image(self, doc, img: Dict[str, Any], number: int, vlm_budget: List[int]) -> ImageExtraction:
        image_id = img.get("image_id") or f"{doc.doc_uid}_img_{number:02d}"
        local = img.get("local_path") or ""
        img_path = _resolve_local(local)
        preceding = img.get("preceding_context", "") or ""
        following = img.get("following_context", "") or ""

        rec = ImageExtraction(
            extraction_id=f"{doc.doc_uid}_imgext_{number:02d}",
            doc_uid=doc.doc_uid,
            circular_id=doc.circular_id,
            image_id=image_id,
            image_number=number,
            image_start_image_number=number,
            image_end_image_number=number,
            source_type=img.get("source_type", "HTML"),
            local_path=local,
            image_category=img.get("image_category", "unknown"),
            method_used=None,
            anchor_marker=img.get("anchor_marker"),
        )

        if not img_path:
            rec.status = "FAILED"
            rec.failure_reason = "image file not found on disk"
            rec.methods_attempted.append({"method": "locate", "status": "failed", "reason": rec.failure_reason})
            return rec

        for method in IMAGE.methods:
            if method == "rapid_latex_ocr":
                ok, used, out = self._try_rapid_latex(img_path)
            elif method == "vlm_gemini":
                if vlm_budget[0] <= 0:
                    ok, used, out = False, "vlm_gemini", "per-document VLM budget reached"
                else:
                    vlm_budget[0] -= 1
                    ok, used, out = self._try_vlm(img_path, preceding, following)
            elif method == "context_only":
                desc = img.get("agent_description") or ""
                ok = bool(desc)
                used, out = "context_only", desc
                if ok:
                    # Context text is NOT a faithful transcription.
                    rec.methods_attempted.append({"method": used, "status": "usable_description", "reason": None})
                    rec.method_used = used
                    rec.status = "OFFLINE_ONLY"
                    rec.failure_reason = "no faithful extraction method succeeded; context description only"
                    return rec
                else:
                    rec.methods_attempted.append({"method": used, "status": "failed", "reason": "no description"})
                    continue
            else:
                ok, used, out = False, method, "unknown method"
                rec.methods_attempted.append({"method": used, "status": "skipped", "reason": out})
                continue

            rec.methods_attempted.append({"method": used, "status": "ok" if ok else "failed", "reason": None if ok else out})
            if ok:
                rec.method_used = used
                rec.status = "OK"
                rec.extracted_text = out
                rec.failure_reason = None
                return rec

        rec.status = "FAILED"
        rec.failure_reason = "; ".join(
            f"{a['method']}:{a['reason']}" for a in rec.methods_attempted if a.get("reason")
        ) or "all methods failed"
        return rec

    # ------------------------------------------------------------------ #
    # Document-level: process all images + wrap the Markdown
    # ------------------------------------------------------------------ #
    def process_document(self, doc) -> Tuple[str, List[ImageExtraction]]:
        records: List[ImageExtraction] = []
        budget = [IMAGE.max_vlm_images]
        by_id: Dict[str, ImageExtraction] = {}

        for i, img in enumerate(doc.images, start=1):
            rec = self.process_image(doc, img, i, budget)
            records.append(rec)
            by_id[rec.image_id] = rec

        enhanced = self._wrap_markdown(doc.clean_markdown, by_id)
        return enhanced, records

    def _wrap_markdown(self, markdown: str, by_id: Dict[str, ImageExtraction]) -> str:
        lines = markdown.splitlines()
        out: List[str] = []
        i = 0
        n = len(lines)
        while i < n:
            m = _IMAGE_START_RE.match(lines[i].strip())
            if not m:
                out.append(lines[i])
                i += 1
                continue
            image_id = m.group(1)
            rec = by_id.get(image_id)
            # block = contiguous non-empty lines
            start = i
            end = i
            while end < n and lines[end].strip() != "":
                end += 1
            block = lines[start:end]
            number = rec.image_number if rec else 0
            status = rec.status if rec else "UNTRACKED"
            out.append(
                f'<!-- IMAGE_START image_number="{number}" image_id="{image_id}" '
                f'start="{number}" end="{number}" status="{status}" -->'
            )
            out.extend(block)
            if rec and rec.status == "OK" and rec.extracted_text:
                out.append("")
                out.append(f"> *Extracted content ({rec.method_used}):*")
                out.append(">")
                for ln in rec.extracted_text.splitlines():
                    out.append(f"> {ln}")
            elif rec and rec.status in ("FAILED", "OFFLINE_ONLY"):
                out.append("")
                out.append(f"> *Image extraction {rec.status}:* {rec.failure_reason or 'no transcription'}")
            out.append(f'<!-- IMAGE_END image_number="{number}" image_id="{image_id}" -->')
            i = end
        return "\n".join(out)