"""
========================================================================================
SIDE-BY-SIDE COMPARISON REPORT GENERATOR (CIRCULAR 13730)
File: experiments/circular_13730/compare_results.py
========================================================================================
PURPOSE:
Combines outputs from all executed extraction methods:
  - Method 1: RapidOCR (Lightweight CPU ONNX)
  - Method 2: Specialized Math OCR (if run)
  - Method 3: Deterministic HTML/PDF Table Parsers (Selectolax + 2D Grid + pdfplumber)
  - Method 4: Unified VLM API with Key Rotation (Gemini 2.5 Flash / OpenRouter)
  - Method 5: Local Offline VLM (Ollama qwen2.5vl:3b)
and produces outputs/COMPARISON_REPORT.md so you can compare outputs side-by-side
for each of the 38 images and 2 tables and pick the best method per case.
"""

import json
from pathlib import Path
from typing import Any, Dict

try:
    from .config import ASSET_MANIFEST_PATH, OUTPUTS_DIR, setup_logger
except ImportError:
    from config import ASSET_MANIFEST_PATH, OUTPUTS_DIR, setup_logger


def _load_json(name: str) -> Dict[str, Any]:
    p = OUTPUTS_DIR / name
    if p.is_file():
        return json.loads(p.read_text(encoding="utf-8"))
    return {}


def _index_by_id(records: list, id_key: str) -> Dict[str, Dict[str, Any]]:
    return {str(r.get(id_key)): r for r in records if r.get(id_key)}


def build_comparison_report() -> Path:
    logger = setup_logger()
    manifest = json.loads(ASSET_MANIFEST_PATH.read_text(encoding="utf-8"))
    images = manifest.get("images", [])
    tables = manifest.get("tables", [])

    m1 = _load_json("method_1_rapidocr.json")
    m2 = _load_json("method_2_math_ocr.json")
    m3 = _load_json("method_3_tables.json")
    m4 = _load_json("method_4_vlm_api.json")
    m5 = _load_json("method_5_local_ollama_vlm.json")
    if not m5:
        m5 = _load_json("method_5_local_vlm.json")

    m1_map = _index_by_id(m1.get("results", []), "image_id")
    m2_map = _index_by_id(m2.get("results", []), "image_id")
    m4_img_map = _index_by_id(m4.get("image_results", []), "image_id")
    m5_map = _index_by_id(m5.get("results", []), "image_id")

    m3_tbl_map = _index_by_id(m3.get("html_tables", []), "table_id")
    m4_tbl_map = _index_by_id(m4.get("table_results", []), "table_id")

    lines = [
        "# Circular 13730 Extraction Benchmark — Side-by-Side Comparison Report",
        "",
        f"- **Target URL:** {manifest.get('source_url')}",
        f"- **Extracted Images:** {manifest.get('extracted_images_count')} (Excluded UI `.gif`/logos: {manifest.get('excluded_images_count')})",
        f"- **HTML Tables:** {manifest.get('tables_count')} | **PDF Pages:** {manifest.get('pdf_pages')}",
        "",
        "## 1. Executive Scorecard (Speed, Cost & Coverage)",
        "",
        "| Method | Engine / Model | Execution | Total Time | API Cost | Coverage |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ]

    if m1:
        lines.append(f"| **Method 1** | RapidOCR (ONNX CPU) | Local CPU | {m1.get('total_seconds')}s | `$0.00` | {m1.get('total_images')} images |")
    if m2:
        lines.append(f"| **Method 2** | Specialized Math OCR (`rapid-latex-ocr`) | Local CPU | {m2.get('total_seconds')}s | `$0.00` | {m2.get('total_images')} images |")
    if m3:
        lines.append(f"| **Method 3** | Selectolax ({m3.get('selectolax_ms')}ms) + 2D Grid + pdfplumber | Local CPU | <1s | `$0.00` | {m3.get('html_tables_count')} HTML + {m3.get('pdf_tables_count')} PDF tables |")
    if m4:
        lines.append(
            f"| **Method 4** | Unified VLM API (Key Rotation) | Cloud API | {m4.get('total_seconds')}s | "
            f"`${m4.get('estimated_cost_usd', 0):.5f}` ({m4.get('total_input_tokens', 0)}+{m4.get('total_output_tokens', 0)} tok) | "
            f"{m4.get('total_images')} imgs + {m4.get('total_tables')} tables |"
        )
    if m5:
        lines.append(f"| **Method 5** | Local VLM (`{m5.get('model')}`) | Local GPU/CPU | {m5.get('total_seconds')}s | `$0.00` | {m5.get('total_images')} images |")

    if m4.get("key_telemetry"):
        lines.extend([
            "",
            "### API Key Rotation Telemetry (Method 4)",
            "```json",
            json.dumps(m4["key_telemetry"], indent=2),
            "```",
        ])

    excluded = manifest.get("excluded_images", [])
    if excluded:
        lines.extend([
            "",
            "### Excluded Non-Circular Images Audit (Filtered Out Before OCR/VLM)",
            "",
            "| # | Excluded Source | Filter Reason |",
            "| :--- | :--- | :--- |",
        ])
        for idx, ex in enumerate(excluded, start=1):
            lines.append(f"| {idx} | `{ex.get('src')}` | `{ex.get('reason')}` |")

    if m3:
        lines.extend([
            "",
            "### HTML Parser Benchmark (Method 3)",
            f"- **Selectolax (`Lexbor` C parser):** `{m3.get('selectolax_ms')} ms` vs **BeautifulSoup4:** `{m3.get('bs4_ms')} ms`",
            f"- **PDF Tables Detected via `pdfplumber`:** `{m3.get('pdf_tables_count')}`",
        ])

    lines.extend(["", "## 2. Table Extraction Comparison (HTML Merged Tables)", ""])
    for tbl in tables:
        tid = tbl["table_id"]
        lines.append(f"### {tid} (`{tbl['rows_count']} rows`)\n")
        if tid in m3_tbl_map:
            lines.extend(["#### Method 3: Deterministic 2D Grid", "", m3_tbl_map[tid].get("markdown", ""), ""])
        if tid in m4_tbl_map:
            p4 = m4_tbl_map[tid].get("parsed", {})
            lines.extend([
                f"#### Method 4: VLM Table Agent (`{m4_tbl_map[tid].get('key_slot_used')}`)",
                "",
                p4.get("clean_markdown", ""),
                "",
                f"> **Summary:** {p4.get('regulatory_summary', '')}",
                "",
            ])

    lines.extend(["## 3. Image-by-Image Extraction Comparison (All 38 Images)", ""])
    for item in images:
        iid = item["image_id"]
        lines.extend([
            "---",
            f"### {iid} (`{item['width_px']}x{item['height_px']}` px)",
            f"![{iid}](../raw_and_assets/images/{item['filename']})",
            "",
            f"- **Preceding Context:** {item.get('preceding_context', '')[:180]}",
            "",
        ])
        if iid in m1_map:
            lines.extend([
                f"#### Method 1 — RapidOCR ({m1_map[iid].get('elapsed_seconds')}s | conf={m1_map[iid].get('avg_confidence')})",
                "```text",
                m1_map[iid].get("extracted_text") or "[NONE]",
                "```",
                "",
            ])
        if iid in m2_map:
            lines.extend([
                f"#### Method 2 — Math OCR ({m2_map[iid].get('elapsed_seconds')}s)",
                "",
                m2_map[iid].get("extracted_text") or "[NONE]",
                "",
            ])
        if iid in m4_img_map:
            lines.extend([
                f"#### Method 4 — Cloud Unified VLM (`{m4_img_map[iid].get('content_type')}` | `{m4_img_map[iid].get('key_slot_used')}` | {m4_img_map[iid].get('elapsed_seconds')}s)",
                "",
                m4_img_map[iid].get("markdown_latex") or "[EMPTY]",
                "",
            ])
        if iid in m5_map:
            lines.extend([
                f"#### Method 5 — Local Ollama VLM (`{m5_map[iid].get('content_type')}` | `{m5_map[iid].get('model')}` | {m5_map[iid].get('elapsed_seconds')}s)",
                "",
                m5_map[iid].get("markdown_latex") or "[EMPTY]",
                "",
            ])

    out_path = OUTPUTS_DIR / "COMPARISON_REPORT.md"
    out_path.write_text("\n".join(lines), encoding="utf-8")
    logger.info("Comparison report generated -> %s", out_path)
    return out_path


if __name__ == "__main__":
    build_comparison_report()
