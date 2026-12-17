"""
========================================================================================
METHOD 5: LOCAL MULTIMODAL LLM / VLM (Ollama - qwen2.5vl:3b)
File: experiments/circular_13730/method_5_local_ollama_vlm.py
========================================================================================
PURPOSE:
Evaluates a 100% offline, machine-local Vision-Language Model hosted via Ollama
(default qwen2.5vl:3b sized for 4 GB VRAM GTX 1650 / 16 GB RAM). Requires zero API
keys or internet once pulled, making it easy to benchmark speed & accuracy vs Cloud VLM.
"""

import base64
import hashlib
import json
import time
from pathlib import Path
from typing import Any, Dict, List

import requests

try:
    from .config import (
        ASSET_MANIFEST_PATH,
        LOCAL_VLM_MODEL,
        OLLAMA_BASE_URL,
        OUTPUTS_DIR,
        setup_logger,
    )
    from .method_4_unified_vlm_api import UNIFIED_IMAGE_PROMPT, _strip_json_fences
except ImportError:
    from config import (
        ASSET_MANIFEST_PATH,
        LOCAL_VLM_MODEL,
        OLLAMA_BASE_URL,
        OUTPUTS_DIR,
        setup_logger,
    )
    from method_4_unified_vlm_api import UNIFIED_IMAGE_PROMPT, _strip_json_fences


def _repair_latex_escapes(text: str) -> str:
    """Repairs single-backslash LaTeX sequences mangled by JSON escape decoding in small VLMs."""
    if not text:
        return text
    import re
    text = text.replace("\x08", "\\b").replace("\x0c", "\\f")
    text = re.sub(r"\t(?=(?:ext|imes|au|heta|an|o|riangle|ilde|op)(?![a-zA-Z]))", r"\\t", text)
    text = re.sub(r"\r(?=[a-zA-Z])", r"\\r", text)
    return text


def check_ollama_ready(logger) -> bool:
    """Checks whether Ollama server is reachable and target VLM model is pulled."""
    try:
        r = requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=5)
        r.raise_for_status()
        models = [m.get("name", "") for m in r.json().get("models", [])]
        if any(LOCAL_VLM_MODEL in m for m in models):
            return True
        logger.warning("Ollama reachable, but model '%s' not found. Found: %s", LOCAL_VLM_MODEL, models)
        return False
    except Exception as exc:
        logger.warning("Local Ollama not reachable at %s (%s)", OLLAMA_BASE_URL, exc)
        return False


def run_local_ollama_vlm(max_images: int | None = None) -> Dict[str, Any]:
    logger = setup_logger()
    manifest = json.loads(ASSET_MANIFEST_PATH.read_text(encoding="utf-8"))
    images = manifest.get("images", [])
    if max_images:
        images = images[:max_images]

    if not check_ollama_ready(logger):
        msg = f"Local Ollama server or model '{LOCAL_VLM_MODEL}' not ready."
        logger.error(msg)
        return {"method": "method_5_local_ollama_vlm", "status": "UNAVAILABLE", "error": msg, "results": []}

    logger.info("=== METHOD 5: Running Local Ollama (%s) on %d images ===", LOCAL_VLM_MODEL, len(images))
    cache_path = OUTPUTS_DIR / "cache_local_vlm.json"
    cache: Dict[str, Any] = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.is_file() else {}
    t_total = time.time()
    results: List[Dict[str, Any]] = []
    md_lines = [
        f"# Method 5 Output: Local VLM via Ollama (`{LOCAL_VLM_MODEL}`)",
        "",
    ]

    for idx, item in enumerate(images, start=1):
        img_id = item["image_id"]
        img_path = Path(item["local_path"])
        img_bytes = img_path.read_bytes()
        img_hash = hashlib.sha256(img_bytes).hexdigest()
        t0 = time.time()

        if img_hash in cache:
            parsed = cache[img_hash]
            status = "CACHED"
        else:
            prompt = UNIFIED_IMAGE_PROMPT.format(
                preceding=item.get("preceding_context", "")[:200].replace('"', "'"),
                following=item.get("following_context", "")[:200].replace('"', "'"),
            )
            b64 = base64.b64encode(img_bytes).decode("ascii")

            try:
                resp = requests.post(
                    f"{OLLAMA_BASE_URL}/api/chat",
                    json={
                        "model": LOCAL_VLM_MODEL,
                        "stream": False,
                        "format": "json",
                        "keep_alive": "15m",
                        "options": {"temperature": 0.0, "num_ctx": 4096, "num_predict": 1024},
                        "messages": [{"role": "user", "content": prompt, "images": [b64]}],
                    },
                    timeout=240,
                )
                resp.raise_for_status()
                raw_content = resp.json()["message"]["content"]
                try:
                    parsed = _strip_json_fences(raw_content)
                except Exception:
                    parsed = {"content_type": "raw_text", "markdown_latex": raw_content, "table_json": None}
                if isinstance(parsed, dict) and isinstance(parsed.get("markdown_latex"), str):
                    parsed["markdown_latex"] = _repair_latex_escapes(parsed["markdown_latex"])
                cache[img_hash] = parsed
                cache_path.write_text(json.dumps(cache, indent=2, ensure_ascii=False), encoding="utf-8")
                status = "OK"
            except Exception as exc:
                parsed = {"content_type": "error", "markdown_latex": "", "table_json": None}
                status = f"ERROR: {exc}"
                logger.error("Ollama failed on %s: %s", img_id, exc)

        dur = round(time.time() - t0, 3)
        rec = {
            "image_id": img_id,
            "status": status,
            "model": LOCAL_VLM_MODEL,
            "elapsed_seconds": dur,
            "content_type": parsed.get("content_type", ""),
            "markdown_latex": parsed.get("markdown_latex", ""),
            "table_json": parsed.get("table_json"),
        }
        results.append(rec)
        logger.info("[%d/%d] LOCAL_VLM %s | status=%s | %.2fs", idx, len(images), img_id, status, dur)

        md_lines.extend([
            f"## {img_id} (`{rec['content_type']}` | `{LOCAL_VLM_MODEL}` | {dur}s)",
            "",
            rec["markdown_latex"] or "[EMPTY]",
            "",
        ])

    payload = {
        "method": "method_5_local_ollama_vlm",
        "model": LOCAL_VLM_MODEL,
        "total_images": len(results),
        "total_seconds": round(time.time() - t_total, 2),
        "api_cost_usd": 0.0,
        "results": results,
    }
    (OUTPUTS_DIR / "method_5_local_vlm.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (OUTPUTS_DIR / "method_5_local_vlm.md").write_text("\n".join(md_lines), encoding="utf-8")
    logger.info("METHOD 5 COMPLETE: %d images in %.2fs ($0.00 local)", len(results), payload["total_seconds"])
    return payload


if __name__ == "__main__":
    run_local_ollama_vlm()
