"""
========================================================================================
FULL CIRCULAR MARKDOWN RECONSTRUCTION PER METHOD / CASE (CIRCULAR 13730)
File: experiments/circular_13730/build_full_circular_md.py
========================================================================================
PURPOSE:
Reconstructs the COMPLETE Circular 13730 document in reading order (headings,
paragraphs, clauses, HTML tables, and all 38 embedded image extractions placed in
their exact positions) as separate `.md` files for visual validation against the
original RBI circular:
  1. full_circular_13730_method_1_rapidocr.md        (HTML + Method 1 RapidOCR images)
  2. full_circular_13730_method_2_math_ocr.md        (HTML + Method 2 RapidLaTeXOCR images)
  3. full_circular_13730_method_3_tables.md          (HTML + Method 3 2D Grid tables + PDF note)
  4. full_circular_13730_method_4_vlm_api.md         (HTML + Method 4 VLM tables & VLM images)
  5. full_circular_13730_method_5_local_vlm.md       (HTML + Method 5 Ollama qwen2.5vl:3b images)
  6. full_circular_13730_hybrid_recommended.md       (Modular cost-effective hybrid pipeline)
  7. full_circular_13730_pdf_reference.md            (83-page official PDF text + Annexes II & III)
  8. FULL_CIRCULAR_VALIDATION_INDEX.md               (Navigation guide & quick audit table)
"""

import json
import re
from pathlib import Path
from typing import Any, Callable, Dict, List
from urllib.parse import urljoin

import pymupdf
from bs4 import BeautifulSoup, NavigableString, Tag

try:
    from .config import (
        ASSET_MANIFEST_PATH,
        OUTPUTS_DIR,
        RAW_HTML_PATH,
        RAW_PDF_PATH,
        TARGET_URL,
        setup_logger,
    )
except ImportError:
    from config import (
        ASSET_MANIFEST_PATH,
        OUTPUTS_DIR,
        RAW_HTML_PATH,
        RAW_PDF_PATH,
        TARGET_URL,
        setup_logger,
    )


def _load_json(name: str) -> Dict[str, Any]:
    path = OUTPUTS_DIR / name
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _index_by_id(records: List[Dict[str, Any]], key: str) -> Dict[str, Dict[str, Any]]:
    return {str(r[key]): r for r in records if r.get(key)}


def _inline_to_md(node: Any) -> str:
    """Converts inline HTML formatting inside <p> cleanly into Markdown."""
    if isinstance(node, NavigableString):
        return str(node).replace("\xa0", " ")
    if not isinstance(node, Tag):
        return ""

    name = node.name.lower()
    if name == "br":
        return "  \n"

    inner = "".join(_inline_to_md(c) for c in node.children)

    if name == "a":
        href = (node.get("href") or "").strip()
        txt = " ".join(inner.split())
        if href and txt:
            return f"[{txt}]({urljoin(TARGET_URL, href)})"
        return txt
    if name in ("em", "i"):
        m = re.match(r"^(\s*)(.*?)(\s*)$", inner, re.DOTALL)
        if m and m.group(2).strip():
            return f"{m.group(1)}*{m.group(2).strip()}*{m.group(3)}"
        return inner
    if name in ("strong", "b"):
        m = re.match(r"^(\s*)(.*?)(\s*)$", inner, re.DOTALL)
        if m and m.group(2).strip():
            return f"{m.group(1)}**{m.group(2).strip()}**{m.group(3)}"
        return inner
    if name == "sub":
        t = inner.strip()
        return f"<sub>{t}</sub>" if t else ""
    if name == "sup":
        t = inner.strip()
        return f"<sup>{t}</sup>" if t else ""
    if name == "u":
        return inner
    return inner


def _paragraph_to_md(p: Tag) -> str:
    """Converts a circular body <p> block into clean Markdown heading or paragraph."""
    raw_text = " ".join(p.get_text(" ", strip=True).replace("\xa0", " ").split())
    if not raw_text:
        return ""

    classes = [c.lower() for c in (p.get("class") or [])]
    if "head" in classes:
        if raw_text.startswith("Reserve Bank of India"):
            return f"# {raw_text}"
        return f"## {raw_text}"

    # Purely italicized/underlined short subheadings (e.g., <em><u>Aggregate add-on...</u></em>)
    direct_tags = [c for c in p.children if not (isinstance(c, NavigableString) and not str(c).strip())]
    if (
        len(raw_text) <= 130
        and not raw_text.endswith(".")
        and len(direct_tags) == 1
        and isinstance(direct_tags[0], Tag)
        and direct_tags[0].name.lower() in ("em", "u", "strong", "b")
        and (direct_tags[0].find("u") or direct_tags[0].name.lower() == "u")
    ):
        return f"### {raw_text}"

    md = "".join(_inline_to_md(c) for c in p.children)
    # Normalize spaces line-by-line while preserving explicit <br> breaks
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in md.split("\n")]
    out = "  \n".join(ln for ln in lines if ln)
    if (p.get("align") or "").lower() == "right":
        return f"*{out}*"
    return out


def _render_circular_document(
    title: str,
    subtitle: str,
    td0: Tag,
    img_by_src: Dict[str, Dict[str, Any]],
    tbl_items: List[Dict[str, Any]],
    image_renderer: Callable[[Dict[str, Any]], str],
    table_renderer: Callable[[str, Dict[str, Any]], str],
) -> str:
    """Walks Circular 13730 DOM in exact reading order and injects method outputs."""
    parts: List[str] = [
        f"# {title}",
        "",
        f"> {subtitle}",
        f"> **Source URL:** {TARGET_URL}",
        "> **HTML Coverage Scope:** Main circular body (Paragraphs 1 to 21(2), ending at the Annex III reference link; see `full_circular_13730_pdf_reference.md` for all 83 PDF pages including Annexes II & III).",
        "",
        "---",
        "",
    ]

    img_seq = 0
    tbl_seq = 0

    for child in td0.children:
        if not isinstance(child, Tag):
            continue
        tag_name = child.name.lower()

        if tag_name == "p":
            md_p = _paragraph_to_md(child)
            if md_p:
                parts.append(md_p)
                parts.append("")
        elif tag_name == "div":
            img = child.find("img")
            if img:
                img_seq += 1
                abs_url = urljoin(TARGET_URL, (img.get("src") or "").strip())
                img_meta = img_by_src.get(abs_url) or {
                    "image_id": f"13730_img_{img_seq:02d}",
                    "filename": f"13730_img_{img_seq:02d}.jpg",
                    "width_px": 0,
                    "height_px": 0,
                }
                parts.append(image_renderer(img_meta).rstrip())
                parts.append("")
        elif tag_name == "table":
            tbl_seq += 1
            tid = f"13730_tbl_{tbl_seq:02d}"
            t_meta = tbl_items[tbl_seq - 1] if tbl_seq - 1 < len(tbl_items) else {"table_id": tid}
            parts.append(table_renderer(tid, t_meta).rstrip())
            parts.append("")

    return "\n".join(parts).strip() + "\n"


def _has_balanced_dollars(txt: str) -> bool:
    return txt.replace("$$", "").count("$") % 2 == 0


def _has_balanced_math(txt: str) -> bool:
    return _has_balanced_dollars(txt) and (txt.count("{") == txt.count("}"))


def build_all_full_circular_markdowns() -> List[Path]:
    logger = setup_logger()
    manifest = json.loads(ASSET_MANIFEST_PATH.read_text(encoding="utf-8"))
    raw_html = RAW_HTML_PATH.read_text(encoding="utf-8")

    soup = BeautifulSoup(raw_html, "html.parser")
    td0 = soup.find("table", class_="td").find("td")

    images_meta = manifest.get("images", [])
    tables_meta = manifest.get("tables", [])
    img_by_src = {im["source_url"]: im for im in images_meta}

    m1_map = _index_by_id(_load_json("method_1_rapidocr.json").get("results", []), "image_id")
    m2_map = _index_by_id(_load_json("method_2_math_ocr.json").get("results", []), "image_id")
    m3_data = _load_json("method_3_tables.json")
    m3_tbl_map = _index_by_id(m3_data.get("html_tables", []), "table_id")
    m4_data = _load_json("method_4_vlm_api.json")
    m4_img_map = _index_by_id(m4_data.get("image_results", []), "image_id")
    m4_tbl_map = _index_by_id(m4_data.get("table_results", []), "table_id")
    m5_map = _index_by_id(_load_json("method_5_local_vlm.json").get("results", []), "image_id")

    def img_tag_header(meta: Dict[str, Any], badge: str) -> str:
        iid = meta["image_id"]
        fn = meta["filename"]
        dims = f"{meta.get('width_px', '?')}x{meta.get('height_px', '?')} px"
        return f"> **[Image `{iid}` ({dims}) | {badge}]** — [View original `{fn}`](../raw_and_assets/images/{fn})"

    def tbl_m3_fallback(tid: str, note: str) -> str:
        md = m3_tbl_map.get(tid, {}).get("markdown", "[Table missing]")
        return f"> **[HTML Table `{tid}` | {note}]**\n\n{md}"

    def tbl_m4_normalized(tid: str, note: str) -> str:
        p = m4_tbl_map.get(tid, {}).get("parsed", {})
        md = p.get("clean_markdown") or m3_tbl_map.get(tid, {}).get("markdown", "")
        summary = p.get("regulatory_summary", "")
        block = f"> **[HTML Table `{tid}` | {note}]**\n\n{md}"
        if summary:
            block += f"\n\n> *Table Summary:* {summary}"
        return block

    # Renderers per case
    def render_m1_img(meta: Dict[str, Any]) -> str:
        rec = m1_map.get(meta["image_id"], {})
        txt = rec.get("extracted_text") or "[NO TEXT DETECTED]"
        hdr = img_tag_header(meta, f"Method 1: RapidOCR | {rec.get('elapsed_seconds', '?')}s | conf={rec.get('avg_confidence', '?')}")
        return f"{hdr}\n\n```text\n{txt}\n```"

    def render_m2_img(meta: Dict[str, Any]) -> str:
        rec = m2_map.get(meta["image_id"], {})
        raw = (rec.get("raw_latex") or "").strip()
        hdr = img_tag_header(meta, f"Method 2: RapidLaTeXOCR | {rec.get('elapsed_seconds', '?')}s | status={rec.get('status', '?')}")
        if not raw:
            return f"{hdr}\n\n`[NO LATEX OUTPUT]`"
        if not rec.get("exceeds_max_dims") and _has_balanced_math(raw):
            return f"{hdr}\n\n$$\n{raw}\n$$\n\n```latex\n{raw}\n```"
        return f"{hdr}\n\n```latex\n{raw}\n```"

    def render_m3_img(meta: Dict[str, Any]) -> str:
        return img_tag_header(meta, "Method 3: Deterministic HTML/Table parser only — image OCR not run in Method 3")

    def render_m4_img(meta: Dict[str, Any]) -> str:
        rec = m4_img_map.get(meta["image_id"], {})
        md = rec.get("markdown_latex") or "[EMPTY]"
        hdr = img_tag_header(meta, f"Method 4: Cloud Unified VLM | `{rec.get('content_type', '')}` | key=`{rec.get('key_slot_used', '')}`")
        if _has_balanced_dollars(md):
            return f"{hdr}\n\n{md}"
        return f"{hdr}\n\n```text\n{md}\n```"

    def render_m5_img(meta: Dict[str, Any]) -> str:
        rec = m5_map.get(meta["image_id"], {})
        status = rec.get("status", "UNKNOWN")
        ctype = rec.get("content_type", "")
        md = rec.get("markdown_latex") or ""
        hdr = img_tag_header(meta, f"Method 5: Local Ollama (`qwen2.5vl:3b`) | `{ctype or status}` | {rec.get('elapsed_seconds', '?')}s")
        if "ERROR" in status or not md:
            return f"{hdr}\n\n`[EXTRACTION FAILED: {status}]`"
        if ctype == "raw_text" or not _has_balanced_dollars(md):
            return f"{hdr}\n\n```text\n{md}\n```"
        return f"{hdr}\n\n{md}"

    def render_hybrid_img(meta: Dict[str, Any]) -> str:
        iid = meta["image_id"]
        r2 = m2_map.get(iid, {})
        r4 = m4_img_map.get(iid, {})
        # Hybrid Rule: Use $0.00 RapidLaTeXOCR for compact standalone equations matching single-formula max_dims (e.g., img_02, img_03, img_27)
        if r4.get("content_type") == "standalone_formula" and not r2.get("exceeds_max_dims") and r2.get("raw_latex"):
            raw = r2["raw_latex"].strip()
            hdr = img_tag_header(meta, "Hybrid Case: Standalone Formula -> Method 2 `RapidLaTeXOCR` ($0.00)")
            if _has_balanced_math(raw):
                return f"{hdr}\n\n$$\n{raw}\n$$"
        md = r4.get("markdown_latex") or "[EMPTY]"
        hdr = img_tag_header(meta, f"Hybrid Case: `{r4.get('content_type', '')}` -> Method 4 Cloud VLM (`gemini-2.5-flash`)")
        return f"{hdr}\n\n{md}"

    def render_hybrid_tbl(tid: str, t_meta: Dict[str, Any]) -> str:
        m3_t = m3_tbl_map.get(tid, {})
        # Route unmerged simple tables deterministically ($0.00); route complex merged header spans (colspan=2 on Table 2) to VLM Table Agent
        if tid == "13730_tbl_01":
            return tbl_m3_fallback(tid, "Hybrid Case: Clean Schema Table -> Method 3 Deterministic 2D Grid ($0.00)")
        return tbl_m4_normalized(tid, "Hybrid Case: Complex Merged Colspan Table -> Method 4 VLM Table Agent")

    specs = [
        (
            "full_circular_13730_method_1_rapidocr.md",
            "Circular 13730 (Full Validation View) — Method 1: Manual HTML + RapidOCR (CPU ONNX)",
            "Prose via BS4/HTML; HTML tables via baseline 2D grid; all 38 images via Method 1 (`RapidOCR`, $0.00).",
            render_m1_img,
            lambda tid, _: tbl_m3_fallback(tid, "Deterministic 2D Grid baseline; Method 1 handles images only"),
        ),
        (
            "full_circular_13730_method_2_math_ocr.md",
            "Circular 13730 (Full Validation View) — Method 2: Manual HTML + RapidLaTeXOCR (Pix2Tex ONNX)",
            "Prose via BS4/HTML; HTML tables via baseline 2D grid; all 38 images via Method 2 (`rapid-latex-ocr`, $0.00).",
            render_m2_img,
            lambda tid, _: tbl_m3_fallback(tid, "Deterministic 2D Grid baseline; Method 2 handles images only"),
        ),
        (
            "full_circular_13730_method_3_tables.md",
            "Circular 13730 (Full Validation View) — Method 3: Selectolax + Deterministic 2D Grid Tables",
            "Deterministic HTML text + 2D grid HTML tables (`Table 1` & `Table 2`, showing literal `colspan` behavior) without image OCR.",
            render_m3_img,
            lambda tid, _: tbl_m3_fallback(tid, "Method 3: Deterministic 2D Grid ($0.00)"),
        ),
        (
            "full_circular_13730_method_4_vlm_api.md",
            "Circular 13730 (Full Validation View) — Method 4: Cloud Unified VLM (Gemini 2.5 Flash + Key Rotation)",
            "Prose via HTML; HTML tables via Method 4 VLM Table Agent; all 38 images via Method 4 Unified VLM (`gemini-2.5-flash`).",
            render_m4_img,
            lambda tid, _: tbl_m4_normalized(tid, "Method 4: VLM Table Agent (Semantically Normalized)"),
        ),
        (
            "full_circular_13730_method_5_local_vlm.md",
            "Circular 13730 (Full Validation View) — Method 5: Local Offline VLM (Ollama qwen2.5vl:3b)",
            "Prose via HTML; HTML tables via baseline 2D grid; all 38 images via local Ollama `qwen2.5vl:3b` ($0.00).",
            render_m5_img,
            lambda tid, _: tbl_m3_fallback(tid, "Deterministic 2D Grid baseline; Method 5 handles images only"),
        ),
        (
            "full_circular_13730_hybrid_recommended.md",
            "Circular 13730 (Full Validation View) — Recommended Modular Cost-Effective Hybrid",
            "Manual HTML prose + Method 3 for simple `Table 1` + Method 2 (`RapidLaTeXOCR`) for compact formulas + Method 4 VLM only for complex `Table 2` and dense mixed/table images.",
            render_hybrid_img,
            render_hybrid_tbl,
        ),
    ]

    generated: List[Path] = []
    for fname, title, sub, img_fn, tbl_fn in specs:
        content = _render_circular_document(title, sub, td0, img_by_src, tables_meta, img_fn, tbl_fn)
        out_path = OUTPUTS_DIR / fname
        out_path.write_text(content, encoding="utf-8")
        generated.append(out_path)
        logger.info("Generated full circular validation Markdown -> %s (%d bytes)", out_path.name, len(content.encode("utf-8")))

    # Also generate full 83-page PDF text + pdfplumber reference file
    pdf_lines: List[str] = [
        "# Circular 13730 — Official PDF Reference Extraction (83 Pages via PyMuPDF + pdfplumber)",
        "",
        f"> **PDF Path:** `raw_and_assets/pdf/circular_13730.pdf`",
        f"> **Note:** Includes full circular body AND Annex II / Annex III disclosure templates (pages 66–83), extracted raw so you can compare HTML scope vs PDF scope and inspect PDF-only math flattening artifacts (e.g., doubled italic math characters).",
        "",
        "---",
        "",
    ]
    if RAW_PDF_PATH.exists():
        doc = pymupdf.open(str(RAW_PDF_PATH))
        for pno, page in enumerate(doc, start=1):
            pdf_lines.append(f"## PDF Page {pno}")
            pdf_lines.append("")
            txt = page.get_text("text").strip()
            pdf_lines.append("```text")
            pdf_lines.append(txt)
            pdf_lines.append("```")
            pdf_lines.append("")
    pdf_ref_path = OUTPUTS_DIR / "full_circular_13730_pdf_reference.md"
    pdf_ref_path.write_text("\n".join(pdf_lines), encoding="utf-8")
    generated.append(pdf_ref_path)
    logger.info("Generated PDF reference Markdown -> %s (%d bytes)", pdf_ref_path.name, pdf_ref_path.stat().st_size)

    # Create master validation index linking all files clearly
    index_lines = [
        "# Circular 13730 — Complete Circular Validation Index",
        "",
        "Compare the full reconstructed circular across every case directly against the original RBI webpage:",
        f"- **Original Webpage:** {TARGET_URL}",
        "- **Side-by-Side Image/Table Benchmark:** [COMPARISON_REPORT.md](./COMPARISON_REPORT.md)",
        "",
        "## Generated Full-Circular Markdown Files (Ready for Validation)",
        "",
        "| Case / Method | File | Prose & Tables | All 38 Embedded Images | Best For Inspecting |",
        "| :--- | :--- | :--- | :--- | :--- |",
        "| **Case 1 (Method 1)** | [full_circular_13730_method_1_rapidocr.md](./full_circular_13730_method_1_rapidocr.md) | HTML + 2D grid baseline | `RapidOCR` (CPU ONNX) | OCR speed & formula/symbol degradation (`8` vs `δ`) |",
        "| **Case 2 (Method 2)** | [full_circular_13730_method_2_math_ocr.md](./full_circular_13730_method_2_math_ocr.md) | HTML + 2D grid baseline | `RapidLaTeXOCR` (Pix2Tex ONNX) | Clean single-line equations (`img_02/03/27`) vs dense-block noise |",
        "| **Case 3 (Method 3)** | [full_circular_13730_method_3_tables.md](./full_circular_13730_method_3_tables.md) | `Selectolax` + 2D Grid HTML tables | Placeholders only (no image OCR) | Deterministic HTML text + raw `colspan=2` behavior on `Table 2` |",
        "| **Case 4 (Method 4)** | [full_circular_13730_method_4_vlm_api.md](./full_circular_13730_method_4_vlm_api.md) | HTML + VLM normalized tables | Cloud VLM (`gemini-2.5-flash`) | Highest accuracy end-to-end text + LaTeX + semantic tables |",
        "| **Case 5 (Method 5)** | [full_circular_13730_method_5_local_vlm.md](./full_circular_13730_method_5_local_vlm.md) | HTML + 2D grid baseline | Local Ollama (`qwen2.5vl:3b`) | Offline `$0.00` VLM accuracy vs missing clauses / loops / `HTTP 500` |",
        "| **Case 6 (Hybrid)** | [full_circular_13730_hybrid_recommended.md](./full_circular_13730_hybrid_recommended.md) | Manual HTML + Method 3 (`Table 1`) + VLM (`Table 2`) | Method 2 (`img_02/03/27`) + Method 4 (dense/tables) | Cost-effective modular production candidate |",
        "| **PDF Reference** | [full_circular_13730_pdf_reference.md](./full_circular_13730_pdf_reference.md) | `PyMuPDF` full 83 pages | Inline in PDF pages | Comparing HTML scope (`1..21(2)`) vs PDF Annexes II & III |",
        "",
    ]
    index_path = OUTPUTS_DIR / "FULL_CIRCULAR_VALIDATION_INDEX.md"
    index_path.write_text("\n".join(index_lines), encoding="utf-8")
    generated.append(index_path)
    logger.info("Generated validation index -> %s", index_path.name)
    return generated


if __name__ == "__main__":
    build_all_full_circular_markdowns()
