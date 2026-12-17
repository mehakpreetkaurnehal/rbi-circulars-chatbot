"""
========================================================================================
METHOD 1: LIGHTWEIGHT CPU OCR (RapidOCR - ONNX)
File: experiments/circular_13730/method_1_rapidocr.py
========================================================================================
PURPOSE:
Evaluates RapidOCR (lightweight ~15 MB CPU ONNX OCR) across all 38 extracted images
from Circular 13730. Demonstrates strength on plain text vs. limitations on stacked math
fractions, Greek symbols, and summations.
"""

import json
import time
from typing import Any, Dict, List

from rapidocr_onnxruntime import RapidOCR

try:
    from .config import ASSET_MANIFEST_PATH, OUTPUTS_DIR, setup_logger
except ImportError:
    from config import ASSET_MANIFEST_PATH, OUTPUTS_DIR, setup_logger


def run_rapidocr() -> Dict[str, Any]:
    logger = setup_logger()
    manifest = json.loads(ASSET_MANIFEST_PATH.read_text(encoding="utf-8"))
    images = manifest.get("images", [])

    logger.info("=== METHOD 1: Running RapidOCR (ONNX CPU) on %d images ===", len(images))
    t_total = time.time()
    ocr = RapidOCR()

    results: List[Dict[str, Any]] = []
    md_lines = [
        "# Method 1 Output: RapidOCR (Lightweight CPU ONNX)",
        "",
        f"Total Images Processed: **{len(images)}**",
        "",
    ]

    for item in images:
        t0 = time.time()
        img_id = item["image_id"]
        img_path = item["local_path"]

        try:
            res, elapse = ocr(img_path)
            lines = [line[1] for line in res] if res else []
            avg_conf = round(sum(line[2] for line in res) / len(res), 4) if res else 0.0
            extracted_text = "\n".join(lines)
            status = "OK"
        except Exception as exc:
            extracted_text = ""
            avg_conf = 0.0
            status = f"ERROR: {exc}"
            logger.error("RapidOCR failed on %s: %s", img_id, exc)

        dur = round(time.time() - t0, 3)
        results.append({
            "image_id": img_id,
            "status": status,
            "avg_confidence": avg_conf,
            "elapsed_seconds": dur,
            "extracted_text": extracted_text,
        })

        md_lines.extend([
            f"## {img_id} (`{item['width_px']}x{item['height_px']}` | {dur}s | conf={avg_conf})",
            "```text",
            extracted_text or "[NO TEXT DETECTED]",
            "```",
            "",
        ])

    payload = {
        "method": "method_1_rapidocr",
        "total_images": len(results),
        "total_seconds": round(time.time() - t_total, 2),
        "api_cost_usd": 0.0,
        "results": results,
    }

    (OUTPUTS_DIR / "method_1_rapidocr.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (OUTPUTS_DIR / "method_1_rapidocr.md").write_text("\n".join(md_lines), encoding="utf-8")
    logger.info("METHOD 1 COMPLETE: %d images in %.2fs ($0.00)", len(results), payload["total_seconds"])
    return payload


if __name__ == "__main__":
    run_rapidocr()
