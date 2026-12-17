"""
========================================================================================
METHOD 6: CHEAP-TO-EXPENSIVE PDF PAGE DECISION ROUTER (HTML-FIRST + PDF FALLBACK)
File: experiments/circular_13730/method_6_pdf_decision_router.py
========================================================================================
PURPOSE:
Implements and validates a cost-optimized PDF extraction router inside
experiments/circular_13730/ before integrating into the main preprocessing pipeline:
  1. SIMPLE_TEXT ($0.00): Digital prose pages extracted via PyMuPDF (filters top Page-1
     RBI letterhead emblem, standalone page numbers, and Withdrawn watermarks).
  2. SIMPLE_PDF_TABLE ($0.00): Pages with clean rectangular tables (cols >= 2, zero
     None-cell padding, no math glyphs) spliced in vertical reading order via pdfplumber.
  3. COMPLEX_PAGE_VLM (~$0.001/page): Scanned pages, real diagram images, broken/merged
     tables, or pages with doubled mathematical Unicode glyphs rendered at 170 DPI JPEG
     and transcribed via Cloud VLM (Gemini 2.5 Flash + Key Rotation + SHA-256 Cache).

Also produces a unified HTML-First + PDF-Annex output combining verified HTML body
(Paras 1-21(2)) with PDF-only Annex II & III (pages 59-83).
"""

import argparse
import hashlib
import json
import re
import time
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pdfplumber
import pymupdf

try:
    from .config import ASSETS_DIR, OUTPUTS_DIR, RAW_PDF_PATH, setup_logger
    from .key_manager import KeyRotationManager
    from .method_4_unified_vlm_api import (
        PRICE_IN_PER_M,
        PRICE_OUT_PER_M,
        _call_gemini_image,
        _call_openrouter_image,
        _normalize_parsed_obj,
    )
except ImportError:
    from config import ASSETS_DIR, OUTPUTS_DIR, RAW_PDF_PATH, setup_logger
    from key_manager import KeyRotationManager
    from method_4_unified_vlm_api import (
        PRICE_IN_PER_M,
        PRICE_OUT_PER_M,
        _call_gemini_image,
        _call_openrouter_image,
        _normalize_parsed_obj,
    )

PDF_PAGES_IMG_DIR = ASSETS_DIR / "pdf_pages"
MATH_UNICODE_RE = re.compile(r"[\U0001D400-\U0001D7FF]")
PAGE_NUM_RE = re.compile(r"^(?:Page\s*)?\d{1,4}(?:\s*of\s*\d{1,4})?$", re.IGNORECASE)
WITHDRAWN_RE = re.compile(r"^\s*withdrawn\s*$", re.IGNORECASE)

PDF_PAGE_VLM_PROMPT = """You are an expert regulatory document parser for Reserve Bank of India (RBI) PDF circulars.
Transcribe EVERY paragraph, heading, bullet, table, and mathematical equation visible on this PDF page accurately into clean Markdown.

Strict Rules:
1. ORDER & COMPLETENESS: Read top-to-bottom verbatim. Do NOT summarize or drop sub-clauses (a), (b), (i), (ii).
2. STRIP PAGE CHROME: Omit standalone margin page numbers (e.g., a single "34" or "78" at top/bottom edge) and any diagonal "WITHDRAWN" watermark.
3. MATH & FORMULAS: Write block equations in $$ ... $$ and inline symbols in $ ... $. Fix PDF font-doubling artifacts (write single clean variables like AddOn, MF_i, \\delta_i, \\sigma_i, \\phi, not doubled letters). Never use raw pipe | inside math; use \\lvert or \\rvert. Inspect every formula cell carefully for leading negative signs inside parentheses/fractions (e.g., \\phi(-\\frac{...}) vs \\phi(\\frac{...}))—do NOT copy signs blindly across rows.
4. TABLES: Convert all tables into clean GitHub-Flavored Markdown tables with aligned columns, merging multi-row/colspan headers cleanly without empty phantom columns. Every row in a Markdown table (header, separator, and data rows) MUST have the exact same column count (e.g., if a top-left header spans 2 columns above index + label columns, output 2 header cells matching the data rows). Mark solid black/shaded N/A cells as `[N/A]` instead of breaking columns. Keep every cell value, percentage, and unit intact.

Return strict JSON with keys:
- "page_type": one of ["tables", "formulas", "tables_and_formulas", "scanned_text", "mixed"]
- "markdown_latex": string with the complete Markdown + LaTeX transcription of this page
"""


def _check_markdown_tables_consistent(md_text: str) -> bool:
    """Checks that each Markdown table block has a consistent pipe-separated column count."""
    lines = md_text.splitlines()
    in_tbl = False
    expected_cols = 0
    for ln in lines:
        s = ln.strip()
        if s.startswith("|") and s.endswith("|"):
            # Count unescaped pipes minus 1
            cols = len(re.findall(r"(?<!\\)\|", s)) - 1
            if not in_tbl:
                in_tbl = True
                expected_cols = cols
            elif cols != expected_cols:
                return False
        else:
            in_tbl = False
            expected_cols = 0
    return True


def _clean_text_block(raw_txt: str, is_page_one: bool) -> str:
    """Normalizes PyMuPDF block text while removing standalone page numbers & watermarks."""
    norm = unicodedata.normalize("NFKD", raw_txt or "").strip()
    if not norm:
        return ""
    if PAGE_NUM_RE.fullmatch(norm) or WITHDRAWN_RE.fullmatch(norm):
        return ""
    # Clean stray horizontal whitespace per line while preserving line breaks
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in norm.splitlines()]
    cleaned = "\n".join(ln for ln in lines if ln and not WITHDRAWN_RE.fullmatch(ln))
    if is_page_one and PAGE_NUM_RE.fullmatch(cleaned):
        return ""
    return cleaned


def _bbox_overlaps(b1: Tuple[float, float, float, float], b2: Tuple[float, float, float, float]) -> bool:
    """Checks vertical/horizontal overlap between a text block and a table bounding box."""
    x0, y0, x1, y1 = b1
    tx0, ty0, tx1, ty1 = b2
    return not (x1 < tx0 + 2 or x0 > tx1 - 2 or y1 < ty0 + 2 or y0 > ty1 - 2)


def _format_pdfplumber_table(rows: List[List[Optional[str]]]) -> str:
    """Converts a clean rectangular pdfplumber matrix into a GitHub-Flavored Markdown table."""
    cleaned = [
        [re.sub(r"\s+", " ", (c or "").replace("\n", " ")).strip().replace("|", "\\|") for c in r]
        for r in rows
        if r and any((c or "").strip() for c in r)
    ]
    if not cleaned:
        return ""
    col_cnt = max(len(r) for r in cleaned)
    norm_rows = [r + [""] * (col_cnt - len(r)) for r in cleaned]
    out = [
        "| " + " | ".join(norm_rows[0]) + " |",
        "| " + " | ".join([":---"] * col_cnt) + " |",
    ]
    for r in norm_rows[1:]:
        out.append("| " + " | ".join(r) + " |")
    return "\n".join(out)


def classify_pdf_page(
    pno: int,
    mpage: pymupdf.Page,
    ppage: pdfplumber.page.Page,
) -> Dict[str, Any]:
    """Deterministically classifies one PDF page as SIMPLE_TEXT, SIMPLE_PDF_TABLE, or COMPLEX_PAGE_VLM."""
    raw_text = mpage.get_text("text") or ""
    char_count = len(raw_text.strip())
    math_glyphs = len(MATH_UNICODE_RE.findall(raw_text))
    page_h = float(mpage.rect.height or 842.0)

    # Filter Page-1 top RBI letterhead emblem (<18% page height) and micro-icons (<45x45)
    real_images = []
    filtered_logos = 0
    for im in mpage.get_image_info():
        w, h = int(im.get("width", 0)), int(im.get("height", 0))
        y1 = float(im.get("bbox", (0, 0, 0, 0))[3])
        if w < 45 and h < 45:
            filtered_logos += 1
            continue
        if pno == 1 and y1 <= 0.18 * page_h and char_count > 300:
            filtered_logos += 1
            continue
        real_images.append((w, h))

    # Inspect tables via pdfplumber (drop 1-column bordered prose boxes)
    found_tables = ppage.find_tables() or []
    multi_col_tables = []
    table_issue = ""
    for ft in found_tables:
        rows = ft.extract() or []
        if not rows:
            continue
        max_c = max(len(r) for r in rows)
        if max_c < 2:
            continue
        tot_cells = sum(len(r) for r in rows)
        none_cells = sum(1 for r in rows for c in r if c is None)
        empty_cells = sum(1 for r in rows for c in r if not (c or "").strip())
        none_ratio = none_cells / max(1, tot_cells)
        empty_ratio = empty_cells / max(1, tot_cells)
        multi_col_tables.append({
            "bbox": ft.bbox,
            "rows": rows,
            "shape": (len(rows), max_c),
            "none_ratio": round(none_ratio, 3),
            "empty_ratio": round(empty_ratio, 3),
        })
        if none_ratio > 0.0 or empty_ratio > 0.15:
            table_issue = f"complex_or_merged_grid(none={none_ratio:.0%},empty={empty_ratio:.0%})"

    reasons: List[str] = []
    if char_count < 50:
        reasons.append("scanned_or_low_text")
    if real_images:
        reasons.append(f"embedded_images({len(real_images)})")
    if math_glyphs >= 4:
        reasons.append(f"math_unicode_glyphs({math_glyphs})")
    if table_issue:
        reasons.append(table_issue)

    if reasons:
        route = "COMPLEX_PAGE_VLM"
    elif multi_col_tables:
        route = "SIMPLE_PDF_TABLE"
        reasons.append(f"clean_rect_tables({[t['shape'] for t in multi_col_tables]})")
    else:
        route = "SIMPLE_TEXT"
        reasons.append("clean_digital_prose" + (f"+top_logo_filtered({filtered_logos})" if filtered_logos else ""))

    return {
        "page": pno,
        "route": route,
        "reasons": reasons,
        "char_count": char_count,
        "math_glyphs": math_glyphs,
        "real_images": real_images,
        "filtered_logos": filtered_logos,
        "multi_col_tables": multi_col_tables,
    }


def extract_simple_pdf_page(
    pno: int,
    mpage: pymupdf.Page,
    multi_col_tables: List[Dict[str, Any]],
) -> str:
    """Deterministically extracts sorted PyMuPDF prose and splices clean pdfplumber Markdown tables."""
    items: List[Tuple[float, float, str]] = []
    tbl_bboxes = [t["bbox"] for t in multi_col_tables]

    for blk in mpage.get_text("blocks"):
        if len(blk) < 5 or not isinstance(blk[4], str):
            continue
        bbox = (float(blk[0]), float(blk[1]), float(blk[2]), float(blk[3]))
        if any(_bbox_overlaps(bbox, tb) for tb in tbl_bboxes):
            continue
        cleaned = _clean_text_block(blk[4], is_page_one=(pno == 1))
        if cleaned:
            items.append((bbox[1], bbox[0], cleaned))

    for idx, tbl in enumerate(multi_col_tables, start=1):
        md_tbl = _format_pdfplumber_table(tbl["rows"])
        if md_tbl:
            tx0, ty0 = float(tbl["bbox"][0]), float(tbl["bbox"][1])
            wrapped = (
                f'<!-- ASSET_START type="pdf_table" page="{pno}" seq="{idx}" method="pdfplumber_simple" -->\n'
                f"{md_tbl}\n"
                f'<!-- ASSET_END type="pdf_table" page="{pno}" seq="{idx}" -->'
            )
            items.append((ty0, tx0, wrapped))

    items.sort(key=lambda x: (round(x[0], 1), round(x[1], 1)))
    return "\n\n".join(x[2] for x in items)


def run_pdf_decision_router(
    pages_subset: Optional[List[int]] = None,
    dpi: int = 220,
) -> Dict[str, Any]:
    logger = setup_logger()
    PDF_PAGES_IMG_DIR.mkdir(parents=True, exist_ok=True)

    if not RAW_PDF_PATH.exists():
        raise FileNotFoundError(f"Missing PDF: {RAW_PDF_PATH}. Run 01_ingest_and_extract.py first.")

    cache_path = OUTPUTS_DIR / "cache_pdf_vlm.json"
    cache: Dict[str, Any] = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.is_file() else {}
    km = KeyRotationManager(logger)

    doc = pymupdf.open(str(RAW_PDF_PATH))
    target_pages = pages_subset or list(range(1, len(doc) + 1))

    logger.info("=== METHOD 6: Running PDF Page Decision Router on %d pages (DPI=%d) ===", len(target_pages), dpi)
    t_total = time.time()
    page_results: List[Dict[str, Any]] = []
    route_counts = {"SIMPLE_TEXT": 0, "SIMPLE_PDF_TABLE": 0, "COMPLEX_PAGE_VLM": 0}
    tot_in_tok, tot_out_tok = 0, 0
    layer1_warnings: List[str] = []

    with pdfplumber.open(str(RAW_PDF_PATH)) as ppdf:
        for pno in target_pages:
            mpage = doc[pno - 1]
            ppage = ppdf.pages[pno - 1]
            t0 = time.time()
            info = classify_pdf_page(pno, mpage, ppage)
            route = info["route"]
            route_counts[route] += 1

            key_used = "LOCAL_DETERMINISTIC"
            status = "OK"
            page_type = route.lower()
            img_file = ""

            if route in ("SIMPLE_TEXT", "SIMPLE_PDF_TABLE"):
                md_out = extract_simple_pdf_page(pno, mpage, info["multi_col_tables"])
            else:
                img_path = PDF_PAGES_IMG_DIR / f"page_{pno:03d}.jpg"
                img_file = img_path.name
                pix = mpage.get_pixmap(dpi=dpi, alpha=False)
                pix.save(str(img_path), jpg_quality=92)
                img_hash = hashlib.sha256(img_path.read_bytes()).hexdigest()

                if img_hash in cache:
                    entry = cache[img_hash]
                    key_used = "CACHE_HIT"
                    status = "CACHED"
                else:
                    try:
                        res, key_used = km.execute_with_rotation(
                            gemini_fn=lambda k, p=img_path: _call_gemini_image(k, p, PDF_PAGE_VLM_PROMPT),
                            openrouter_fn=lambda k, p=img_path: _call_openrouter_image(k, p, PDF_PAGE_VLM_PROMPT),
                        )
                        entry = res
                        cache[img_hash] = entry
                        cache_path.write_text(json.dumps(cache, indent=2, ensure_ascii=False), encoding="utf-8")
                        status = "OK"
                    except Exception as exc:
                        entry = {"parsed": {"page_type": "error", "markdown_latex": ""}, "input_tokens": 0, "output_tokens": 0}
                        key_used = "NONE"
                        status = f"ERROR: {exc}"
                        logger.error("PDF VLM failed on page %d: %s", pno, exc)

                tot_in_tok += int(entry.get("input_tokens", 0) or 0)
                tot_out_tok += int(entry.get("output_tokens", 0) or 0)
                parsed = _normalize_parsed_obj(entry.get("parsed", {}))
                page_type = str(parsed.get("page_type", "mixed"))
                md_out = str(parsed.get("markdown_latex", "")).strip()

                # Layer-1 deterministic validation check ($0.00) with 1-shot targeted self-heal retry
                if md_out:
                    dollars_ok = (md_out.replace("$$", "").count("$") % 2 == 0)
                    braces_ok = (md_out.count("{") == md_out.count("}"))
                    tables_ok = _check_markdown_tables_consistent(md_out)
                    if (not dollars_ok or not braces_ok or not tables_ok) and status != "ERROR":
                        repair_note = (
                            f"\n\nVALIDATION FEEDBACK TO FIX ON RETRY: Previous output failed checks "
                            f"(dollars_ok={dollars_ok}, braces_ok={braces_ok}, tables_ok={tables_ok}). "
                            f"Ensure every Markdown table row (header, separator, and body) has the exact same number of | pipes, "
                            f"and balance every $ and {{ }} in LaTeX."
                        )
                        try:
                            logger.warning("Layer-1 triggered 1-shot self-heal retry on PDF page %d...", pno)
                            res2, key_used = km.execute_with_rotation(
                                gemini_fn=lambda k, p=img_path: _call_gemini_image(k, p, PDF_PAGE_VLM_PROMPT + repair_note),
                                openrouter_fn=lambda k, p=img_path: _call_openrouter_image(k, p, PDF_PAGE_VLM_PROMPT + repair_note),
                            )
                            tot_in_tok += int(res2.get("input_tokens", 0) or 0)
                            tot_out_tok += int(res2.get("output_tokens", 0) or 0)
                            p2 = _normalize_parsed_obj(res2.get("parsed", {}))
                            md2 = str(p2.get("markdown_latex", "")).strip()
                            if md2:
                                md_out = md2
                                entry = res2
                                cache[img_hash] = entry
                                cache_path.write_text(json.dumps(cache, indent=2, ensure_ascii=False), encoding="utf-8")
                                dollars_ok = (md_out.replace("$$", "").count("$") % 2 == 0)
                                braces_ok = (md_out.count("{") == md_out.count("}"))
                                tables_ok = _check_markdown_tables_consistent(md_out)
                        except Exception as exc2:
                            logger.warning("Self-heal retry failed on page %d: %s", pno, exc2)
                    if not dollars_ok or not braces_ok or not tables_ok:
                        layer1_warnings.append(
                            f"page_{pno:03d}: check(dollars_ok={dollars_ok}, braces_ok={braces_ok}, tables_ok={tables_ok})"
                        )

            dur = round(time.time() - t0, 3)
            page_results.append({
                "page": pno,
                "route": route,
                "reasons": info["reasons"],
                "status": status,
                "key_slot_used": key_used,
                "page_type": page_type,
                "rendered_image": img_file,
                "elapsed_seconds": dur,
                "char_count_extracted": len(md_out),
                "markdown": md_out,
            })
            logger.info(
                "[PDF %d/%d] route=%s | reasons=%s | key=%s | chars=%d | %.2fs",
                pno, len(doc), route, info["reasons"], key_used, len(md_out), dur,
            )

    est_cost = round((tot_in_tok / 1_000_000) * PRICE_IN_PER_M + (tot_out_tok / 1_000_000) * PRICE_OUT_PER_M, 6)
    total_dur = round(time.time() - t_total, 2)

    # Assemble clean full PDF Markdown with paired ASSET_START/END boundaries
    md_lines = [
        "# Circular 13730 — Hybrid PDF Extraction Output (Decision Router)",
        "",
        f"- **Pages Processed:** `{len(page_results)}` / `{len(doc)}` (`dpi={dpi}`)",
        f"- **Route Counts:** `SIMPLE_TEXT={route_counts['SIMPLE_TEXT']}`, `SIMPLE_PDF_TABLE={route_counts['SIMPLE_PDF_TABLE']}`, `COMPLEX_PAGE_VLM={route_counts['COMPLEX_PAGE_VLM']}`",
        f"- **Tokens / Estimated Cost:** `{tot_in_tok}` in + `{tot_out_tok}` out (`${est_cost:.5f}`)",
        f"- **Layer-1 Deterministic Math Validation Warnings:** `{len(layer1_warnings)}` {layer1_warnings if layer1_warnings else ''}",
        "",
        "---",
        "",
    ]

    for rec in page_results:
        pno = rec["page"]
        img_note = f" — [View rendered page](../raw_and_assets/pdf_pages/{rec['rendered_image']})" if rec["rendered_image"] else ""
        md_lines.extend([
            f'<!-- ASSET_START type="pdf_page" page="{pno}" route="{rec["route"]}" method="{rec["key_slot_used"]}" -->',
            f"> **[PDF Page {pno} | `{rec['route']}` | `{', '.join(rec['reasons'])}` | `{rec['key_slot_used']}`]**{img_note}",
            "",
            rec["markdown"] or "`[EMPTY]`",
            "",
            f'<!-- ASSET_END type="pdf_page" page="{pno}" -->',
            "",
        ])

    payload = {
        "method": "method_6_pdf_decision_router",
        "pdf_total_pages": len(doc),
        "pages_processed": len(page_results),
        "route_counts": route_counts,
        "total_seconds": total_dur,
        "total_input_tokens": tot_in_tok,
        "total_output_tokens": tot_out_tok,
        "estimated_cost_usd": est_cost,
        "layer1_warnings": layer1_warnings,
        "key_telemetry": km.telemetry_summary(),
        "pages": page_results,
    }

    suffix = "" if not pages_subset else f"_sample_{len(pages_subset)}"
    json_out = OUTPUTS_DIR / f"method_6_pdf_decision{suffix}.json"
    md_out_path = OUTPUTS_DIR / f"method_6_pdf_decision{suffix}.md"
    json_out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    md_out_path.write_text("\n".join(md_lines), encoding="utf-8")

    # If full PDF ran, also build HTML-First + PDF-Annex (pages 59-83) unified circular file
    if not pages_subset and (OUTPUTS_DIR / "full_circular_13730_hybrid_recommended.md").is_file():
        html_part = (OUTPUTS_DIR / "full_circular_13730_hybrid_recommended.md").read_text(encoding="utf-8")
        annex_pages = [rec for rec in page_results if rec["page"] >= 59]
        annex_lines = [
            "",
            "---",
            "",
            "# Annex II & Annex III (Appended Automatically From Official PDF Pages 59–83 via Decision Router)",
            "",
        ]
        for rec in annex_pages:
            pno = rec["page"]
            img_note = f" — [View rendered page](../raw_and_assets/pdf_pages/{rec['rendered_image']})" if rec["rendered_image"] else ""
            annex_lines.extend([
                f'<!-- ASSET_START type="pdf_page" page="{pno}" route="{rec["route"]}" -->',
                f"> **[PDF Annex Page {pno} | `{rec['route']}`]**{img_note}",
                "",
                rec["markdown"] or "`[EMPTY]`",
                "",
                f'<!-- ASSET_END type="pdf_page" page="{pno}" -->',
                "",
            ])
        unified_path = OUTPUTS_DIR / "full_circular_13730_html_plus_pdf_annexes.md"
        unified_path.write_text(html_part + "\n".join(annex_lines), encoding="utf-8")
        logger.info("Built unified HTML + PDF Annexes file -> %s", unified_path.name)

    logger.info(
        "METHOD 6 COMPLETE: %d pages in %.2fs | routes=%s | tokens=%d+%d | est=$%.5f",
        len(page_results), total_dur, route_counts, tot_in_tok, tot_out_tok, est_cost,
    )
    return payload


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Hybrid PDF Page Decision Router for Circular 13730")
    parser.add_argument("--pages", type=str, default="", help="Comma-separated page numbers (e.g. 1,19,34,76,78); empty = all pages")
    parser.add_argument("--dpi", type=int, default=220, help="Render DPI for complex pages routed to VLM")
    args = parser.parse_args()
    subset = [int(x.strip()) for x in args.pages.split(",") if x.strip()] or None
    run_pdf_decision_router(pages_subset=subset, dpi=args.dpi)
