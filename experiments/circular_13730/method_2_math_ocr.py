"""
========================================================================================
METHOD 2: SPECIALIZED MATH / FORMULA OCR (RapidLaTeXOCR - Pix2Tex ONNX Port)
File: experiments/circular_13730/method_2_math_ocr.py
========================================================================================
PURPOSE:
Evaluates a dedicated mathematical formula recognition model (`rapid-latex-ocr`,
the pure-ONNX port of Pix2Tex / LaTeX-OCR) on all 38 images from Circular 13730.

Demonstrates:
- High accuracy on standalone cropped equations (Case B) at $0.00 API cost
- Expected degradation on full multi-paragraph regulatory formula blocks / dense text
  exceeding single-equation bounds (`max_dims`), highlighting why VLM or layout-split
  routing is needed for dense Case A / Case D images.
"""

import json
import time
from pathlib import Path
from typing import Any, Dict, List

from PIL import Image
from rapid_latex_ocr import LaTeXOCR

try:
    from .config import ASSET_MANIFEST_PATH, OUTPUTS_DIR, setup_logger
except ImportError:
    from config import ASSET_MANIFEST_PATH, OUTPUTS_DIR, setup_logger


def run_math_ocr(max_images: int | None = None) -> Dict[str, Any]:
    logger = setup_logger()
    manifest = json.loads(ASSET_MANIFEST_PATH.read_text(encoding="utf-8"))
    images = manifest.get("images", [])
    if max_images is not None:
        images = images[:max_images]

    logger.info("=== METHOD 2: Initializing RapidLaTeXOCR (Pix2Tex ONNX) ===")
    t_init = time.time()
    model = LaTeXOCR()
    init_s = round(time.time() - t_init, 2)
    max_w, max_h = model.max_dims
    logger.info(
        "RapidLaTeXOCR ready in %.2fs (model max_dims=%sx%s). Running on %d images...",
        init_s, max_w, max_h, len(images),
    )

    t_total = time.time()
    results: List[Dict[str, Any]] = []
    md_lines = [
        "# Method 2 Output: Specialized Math OCR (`rapid-latex-ocr` / Pix2Tex ONNX)",
        "",
        f"- Model `max_dims`: `{max_w}x{max_h}` px",
        f"- Total Images Processed: **{len(images)}**",
        "- API Cost: `$0.00` (Local ONNX CPU)",
        "",
    ]

    for item in images:
        t0 = time.time()
        img_id = item["image_id"]
        img_path = Path(item["local_path"])
        w_px = int(item.get("width_px", 0))
        h_px = int(item.get("height_px", 0))
        exceeds_formula_box = w_px > max_w or h_px > max_h

        try:
            # Normalize palette/RGBA/CMYK JPEG/PNG modes safely to RGB bytes via Pillow
            with Image.open(img_path) as im:
                rgb = im.convert("RGB")
            import io
            buf = io.BytesIO()
            rgb.save(buf, format="PNG")
            raw_latex, _ = model(buf.getvalue())
            raw_latex = (raw_latex or "").strip()
            status = "OK_LARGE_BLOCK" if exceeds_formula_box else "OK"
        except Exception as exc:
            raw_latex = ""
            status = f"ERROR: {exc}"
            logger.error("RapidLaTeXOCR failed on %s: %s", img_id, exc)

        dur = round(time.time() - t0, 3)
        formatted = f"```latex\n{raw_latex}\n```" if raw_latex else ""

        results.append({
            "image_id": img_id,
            "status": status,
            "exceeds_max_dims": exceeds_formula_box,
            "dimensions_px": f"{w_px}x{h_px}",
            "elapsed_seconds": dur,
            "raw_latex": raw_latex,
            "extracted_text": formatted,
        })

        note = " (exceeds single-formula `max_dims`)" if exceeds_formula_box else ""
        md_lines.extend([
            f"## {img_id} (`{w_px}x{h_px}` | {dur}s | `{status}`{note})",
            formatted or "[NO LATEX OUTPUT]",
            "",
        ])

    payload = {
        "method": "method_2_math_ocr",
        "engine": "rapid-latex-ocr (Pix2Tex ONNX)",
        "model_init_seconds": init_s,
        "total_images": len(results),
        "total_seconds": round(time.time() - t_total, 2),
        "api_cost_usd": 0.0,
        "results": results,
    }

    (OUTPUTS_DIR / "method_2_math_ocr.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (OUTPUTS_DIR / "method_2_math_ocr.md").write_text("\n".join(md_lines), encoding="utf-8")
    logger.info(
        "METHOD 2 COMPLETE: %d images in %.2fs ($0.00)",
        len(results), payload["total_seconds"],
    )
    return payload


if __name__ == "__main__":
    run_math_ocr()
