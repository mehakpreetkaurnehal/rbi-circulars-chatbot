"""
========================================================================================
METHOD 4: UNIFIED VISION-LANGUAGE MODEL API WITH KEY ROTATION
File: experiments/circular_13730/method_4_unified_vlm_api.py
========================================================================================
PURPOSE:
Runs the unified multimodal VLM extraction approach across all 38 images AND complex
tables from Circular 13730 using:
  - Tier 1 Pool: GEMINI_KEYS (google-genai SDK, gemini-2.5-flash)
  - Tier 2 Pool: API_KEYS (OpenRouter REST failover)
Includes SHA-256 response caching, token usage & cost tracking, surrounding-context
grounding, and structured JSON output (content_type + LaTeX Markdown + table_json).
"""

import base64
import hashlib
import json
import time
from pathlib import Path
from typing import Any, Dict, List

import requests
from google import genai
from google.genai import types
from PIL import Image

try:
    from .config import (
        ASSET_MANIFEST_PATH,
        GEMINI_MODEL,
        OPENROUTER_MODEL,
        OUTPUTS_DIR,
        setup_logger,
    )
    from .key_manager import KeyRotationManager
except ImportError:
    from config import (
        ASSET_MANIFEST_PATH,
        GEMINI_MODEL,
        OPENROUTER_MODEL,
        OUTPUTS_DIR,
        setup_logger,
    )
    from key_manager import KeyRotationManager

# Gemini 2.5 Flash approximate public pricing per 1M tokens
PRICE_IN_PER_M = 0.30
PRICE_OUT_PER_M = 2.50

UNIFIED_IMAGE_PROMPT = """You are an expert regulatory document parser for Reserve Bank of India (RBI) circulars.
Transcribe ONLY what appears inside the image cleanly into structured JSON.

Surrounding circular context (REFERENCE ONLY so symbols like SF, RC, PFE, MF are unambiguous; DO NOT repeat surrounding text):
- Preceding text: "{preceding}"
- Following text: "{following}"

Strict Rules:
1. PLAIN TEXT: Transcribe verbatim preserving bullet/letter numbering (a), (b), (i), (ii).
2. STANDALONE / INLINE FORMULAS: Convert equations into valid LaTeX wrapped in $$ ... $$ (block) or $ ... $ (inline). Preserve exact Greek letters (delta, rho, alpha), subscripts, superscripts, summations, and absolute bars.
3. TABLES: Output standard Markdown table AND structured table_json. Never use raw pipe characters inside LaTeX; use \\lvert or \\rvert.
4. FIDELITY: Never summarize or invent numbers.

Return strict JSON with keys:
- "content_type": one of ["plain_text", "standalone_formula", "mixed_text_and_formulas", "table", "table_with_formulas"]
- "markdown_latex": string containing the exact transcribed Markdown + LaTeX
- "table_json": object or null (populated only if image contains a table)
"""

COMPLEX_TABLE_PROMPT = """You are an expert financial regulatory parser for RBI circulars.
Convert this RBI HTML table into clean structured JSON without altering or omitting ANY numbers, units, percentages, links, or footnotes.

Clean HTML table:
{table_html}

Return strict JSON with keys:
- "table_title": string
- "normalized_headers": list of unique flattened header strings (combining hierarchical spans cleanly)
- "structured_rows": list of dicts mapping normalized_headers -> cell values
- "clean_markdown": valid GitHub-Flavored Markdown table (repeat merged parent labels cleanly or reflect normalized headers) + footnotes below if present
- "regulatory_summary": concise 2-sentence factual summary of what this table specifies
"""


def _normalize_parsed_obj(obj: Any) -> Dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    if isinstance(obj, list):
        if len(obj) == 1 and isinstance(obj[0], dict):
            return obj[0]
        merged_md = "\n\n".join(str(x.get("markdown_latex", x)) if isinstance(x, dict) else str(x) for x in obj)
        ctypes = [x.get("content_type", "") for x in obj if isinstance(x, dict) and x.get("content_type")]
        tables = [x.get("table_json") for x in obj if isinstance(x, dict) and x.get("table_json")]
        return {
            "content_type": ctypes[0] if ctypes else "mixed_text_and_formulas",
            "markdown_latex": merged_md,
            "table_json": tables[0] if len(tables) == 1 else (tables or None),
        }
    return {"content_type": "raw_text", "markdown_latex": str(obj), "table_json": None}


def _strip_json_fences(txt: str) -> Dict[str, Any]:
    cleaned = txt.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[1] if "\n" in cleaned else cleaned[3:]
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3]
    return _normalize_parsed_obj(json.loads(cleaned.strip()))


def _call_gemini_image(api_key: str, img_path: Path, prompt: str) -> Dict[str, Any]:
    client = genai.Client(api_key=api_key)
    with Image.open(img_path) as img:
        resp = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=[img, prompt],
            config=types.GenerateContentConfig(
                temperature=0.0,
                response_mime_type="application/json",
            ),
        )
    usage = getattr(resp, "usage_metadata", None)
    in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
    out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
    parsed = _strip_json_fences(resp.text)
    return {
        "parsed": parsed,
        "model": GEMINI_MODEL,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
    }


def _call_openrouter_image(api_key: str, img_path: Path, prompt: str) -> Dict[str, Any]:
    b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
    resp = requests.post(
        "https://openrouter.ai/api/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={
            "model": OPENROUTER_MODEL,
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
        timeout=60,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:250]}")
    data = resp.json()
    usage = data.get("usage", {})
    raw_txt = data["choices"][0]["message"]["content"]
    return {
        "parsed": _strip_json_fences(raw_txt),
        "model": OPENROUTER_MODEL,
        "input_tokens": int(usage.get("prompt_tokens", 0) or 0),
        "output_tokens": int(usage.get("completion_tokens", 0) or 0),
    }


def _call_gemini_text(api_key: str, prompt: str) -> Dict[str, Any]:
    client = genai.Client(api_key=api_key)
    resp = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=[prompt],
        config=types.GenerateContentConfig(temperature=0.0, response_mime_type="application/json"),
    )
    usage = getattr(resp, "usage_metadata", None)
    return {
        "parsed": _strip_json_fences(resp.text),
        "model": GEMINI_MODEL,
        "input_tokens": int(getattr(usage, "prompt_token_count", 0) or 0),
        "output_tokens": int(getattr(usage, "candidates_token_count", 0) or 0),
    }


def _call_openrouter_text(api_key: str, prompt: str) -> Dict[str, Any]:
    resp = requests.post(
        "https://openrouter.ai/api/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={
            "model": OPENROUTER_MODEL,
            "temperature": 0.0,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "user", "content": prompt}],
        },
        timeout=60,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:250]}")
    data = resp.json()
    usage = data.get("usage", {})
    return {
        "parsed": _strip_json_fences(data["choices"][0]["message"]["content"]),
        "model": OPENROUTER_MODEL,
        "input_tokens": int(usage.get("prompt_tokens", 0) or 0),
        "output_tokens": int(usage.get("completion_tokens", 0) or 0),
    }


def run_unified_vlm_api(max_images: int | None = None) -> Dict[str, Any]:
    logger = setup_logger()
    manifest = json.loads(ASSET_MANIFEST_PATH.read_text(encoding="utf-8"))
    images = manifest.get("images", [])
    if max_images:
        images = images[:max_images]
    tables = manifest.get("tables", [])

    cache_path = OUTPUTS_DIR / "cache_vlm_api.json"
    cache: Dict[str, Any] = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.is_file() else {}
    km = KeyRotationManager(logger)

    logger.info("=== METHOD 4: Running Unified VLM API on %d images + %d tables ===", len(images), len(tables))
    t_total = time.time()
    tot_in_tok, tot_out_tok = 0, 0
    image_results: List[Dict[str, Any]] = []
    md_lines = [
        "# Method 4 Output: Unified VLM API (Gemini Keys + OpenRouter Rotation)",
        "",
    ]

    for idx, item in enumerate(images, start=1):
        img_id = item["image_id"]
        img_path = Path(item["local_path"])
        img_hash = hashlib.sha256(img_path.read_bytes()).hexdigest()
        t0 = time.time()

        if img_hash in cache:
            entry = cache[img_hash]
            key_used = "CACHE_HIT"
            status = "CACHED"
            tot_in_tok += entry.get("input_tokens", 0)
            tot_out_tok += entry.get("output_tokens", 0)
        else:
            prompt = UNIFIED_IMAGE_PROMPT.format(
                preceding=item.get("preceding_context", "")[:240].replace('"', "'"),
                following=item.get("following_context", "")[:240].replace('"', "'"),
            )
            try:
                res, key_used = km.execute_with_rotation(
                    gemini_fn=lambda k: _call_gemini_image(k, img_path, prompt),
                    openrouter_fn=lambda k: _call_openrouter_image(k, img_path, prompt),
                )
                entry = res
                cache[img_hash] = entry
                cache_path.write_text(json.dumps(cache, indent=2, ensure_ascii=False), encoding="utf-8")
                status = "OK"
                tot_in_tok += res["input_tokens"]
                tot_out_tok += res["output_tokens"]
            except Exception as exc:
                entry = {"parsed": {"content_type": "error", "markdown_latex": "", "table_json": None}, "model": ""}
                key_used = "NONE"
                status = f"ERROR: {exc}"
                logger.error("VLM failed on %s: %s", img_id, exc)

        dur = round(time.time() - t0, 3)
        parsed = _normalize_parsed_obj(entry.get("parsed", {}))
        rec = {
            "image_id": img_id,
            "status": status,
            "key_slot_used": key_used,
            "model": entry.get("model", ""),
            "elapsed_seconds": dur,
            "input_tokens": entry.get("input_tokens", 0),
            "output_tokens": entry.get("output_tokens", 0),
            "content_type": parsed.get("content_type", ""),
            "markdown_latex": parsed.get("markdown_latex", ""),
            "table_json": parsed.get("table_json"),
        }
        image_results.append(rec)
        logger.info(
            "[%d/%d] VLM %s | status=%s | key=%s | type=%s | %.2fs",
            idx, len(images), img_id, status, key_used, rec["content_type"], dur,
        )

        md_lines.extend([
            f"## {img_id} (`{rec['content_type']}` | `{key_used}` | {dur}s)",
            "",
            rec["markdown_latex"] or "[EMPTY]",
            "",
        ])

    # Run Complex Table Agent on HTML tables
    table_results: List[Dict[str, Any]] = []
    md_lines.append("## HTML Tables Processed by VLM Table Agent\n")
    for tbl in tables:
        tbl_id = tbl["table_id"]
        tbl_hash = hashlib.sha256(tbl["raw_html"].encode("utf-8")).hexdigest()
        t0 = time.time()
        if tbl_hash in cache:
            entry = cache[tbl_hash]
            key_used = "CACHE_HIT"
            status = "CACHED"
            tot_in_tok += entry.get("input_tokens", 0)
            tot_out_tok += entry.get("output_tokens", 0)
        else:
            prompt = COMPLEX_TABLE_PROMPT.format(table_html=tbl["raw_html"])
            try:
                res, key_used = km.execute_with_rotation(
                    gemini_fn=lambda k: _call_gemini_text(k, prompt),
                    openrouter_fn=lambda k: _call_openrouter_text(k, prompt),
                )
                entry = res
                cache[tbl_hash] = entry
                cache_path.write_text(json.dumps(cache, indent=2, ensure_ascii=False), encoding="utf-8")
                status = "OK"
                tot_in_tok += res["input_tokens"]
                tot_out_tok += res["output_tokens"]
            except Exception as exc:
                entry = {"parsed": {}, "model": ""}
                key_used = "NONE"
                status = f"ERROR: {exc}"
                logger.error("VLM failed on table %s: %s", tbl_id, exc)
        dur = round(time.time() - t0, 3)
        parsed = _normalize_parsed_obj(entry.get("parsed", {}))
        table_results.append({
            "table_id": tbl_id,
            "status": status,
            "key_slot_used": key_used,
            "elapsed_seconds": dur,
            "parsed": parsed,
        })
        md_lines.extend([
            f"### {tbl_id} (`{key_used}` | {dur}s)",
            "",
            parsed.get("clean_markdown", ""),
            "",
            f"> **Summary:** {parsed.get('regulatory_summary', '')}",
            "",
        ])

    est_cost = round((tot_in_tok / 1_000_000) * PRICE_IN_PER_M + (tot_out_tok / 1_000_000) * PRICE_OUT_PER_M, 6)
    payload = {
        "method": "method_4_unified_vlm_api",
        "total_images": len(image_results),
        "total_tables": len(table_results),
        "total_seconds": round(time.time() - t_total, 2),
        "total_input_tokens": tot_in_tok,
        "total_output_tokens": tot_out_tok,
        "estimated_cost_usd": est_cost,
        "key_telemetry": km.telemetry_summary(),
        "image_results": image_results,
        "table_results": table_results,
    }

    (OUTPUTS_DIR / "method_4_vlm_api.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (OUTPUTS_DIR / "method_4_vlm_api.md").write_text("\n".join(md_lines), encoding="utf-8")
    logger.info(
        "METHOD 4 COMPLETE: %d imgs, %d tbls | %.2fs | tokens=%d+%d | est=$%.5f",
        len(image_results), len(table_results), payload["total_seconds"], tot_in_tok, tot_out_tok, est_cost,
    )
    return payload


if __name__ == "__main__":
    run_unified_vlm_api()
