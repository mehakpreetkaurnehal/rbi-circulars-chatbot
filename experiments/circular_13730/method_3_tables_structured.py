"""
========================================================================================
METHOD 3: DETERMINISTIC HTML (Selectolax + BS4 2D Grid) & PDF (pdfplumber) TABLES
File: experiments/circular_13730/method_3_tables_structured.py
========================================================================================
PURPOSE:
Extracts and normalizes structured tables from Circular 13730 deterministically:
1. Benchmarks Selectolax C-parser vs BeautifulSoup4 on raw HTML parsing speed.
2. Unfolds HTML rowspan/colspan cells (Table 1 & Table 2) onto a 2D grid matrix.
3. Extracts PDF bordered tables via pdfplumber with clean JSON + Markdown output.
"""

import json
import re
import time
from typing import Any, Dict, List

import pdfplumber
from bs4 import BeautifulSoup
from selectolax.lexbor import LexborHTMLParser

try:
    from .config import ASSET_MANIFEST_PATH, OUTPUTS_DIR, RAW_HTML_PATH, RAW_PDF_PATH, setup_logger
except ImportError:
    from config import ASSET_MANIFEST_PATH, OUTPUTS_DIR, RAW_HTML_PATH, RAW_PDF_PATH, setup_logger


def _unfold_html_table(raw_table_html: str) -> Dict[str, Any]:
    soup = BeautifulSoup(raw_table_html, "html.parser")
    tbl = soup.find("table")
    trs = tbl.find_all("tr") if tbl else []
    grid: Dict[tuple[int, int], str] = {}
    max_c = 0
    is_merged = False

    for r_idx, tr in enumerate(trs):
        c_idx = 0
        for cell in tr.find_all(["td", "th"], recursive=False):
            while (r_idx, c_idx) in grid:
                c_idx += 1
            rs = max(1, int(cell.get("rowspan") or 1))
            cs = max(1, int(cell.get("colspan") or 1))
            if rs > 1 or cs > 1:
                is_merged = True
            txt = re.sub(r"\s+", " ", cell.get_text(" ", strip=True).replace("\xa0", " ")).strip()
            txt = txt.replace("|", "\\|")
            for dr in range(rs):
                for dc in range(cs):
                    grid[(r_idx + dr, c_idx + dc)] = txt
            c_idx += cs
            max_c = max(max_c, c_idx)

    n_rows = max((r for r, _ in grid.keys()), default=-1) + 1
    matrix = [[grid.get((r, c), "") for c in range(max_c)] for r in range(n_rows)]
    matrix = [r for r in matrix if any(r)]

    caption = ""
    if matrix and max_c >= 2 and len(matrix) >= 3 and len(set(matrix[0])) == 1 and matrix[0][0]:
        caption = matrix[0][0]
        matrix = matrix[1:]

    headers = matrix[0] if matrix else []
    md_lines = []
    if caption:
        md_lines.append(f"**{caption}**\n")
    if headers:
        md_lines.append("| " + " | ".join(headers) + " |")
        md_lines.append("| " + " | ".join([":---"] * len(headers)) + " |")
        for r in matrix[1:]:
            md_lines.append("| " + " | ".join(r) + " |")

    return {
        "caption": caption,
        "is_merged": is_merged,
        "rows": len(matrix),
        "cols": len(headers),
        "headers": headers,
        "data_rows": matrix[1:],
        "markdown": "\n".join(md_lines),
    }


def run_table_extraction() -> Dict[str, Any]:
    logger = setup_logger()
    manifest = json.loads(ASSET_MANIFEST_PATH.read_text(encoding="utf-8"))
    raw_html = RAW_HTML_PATH.read_text(encoding="utf-8")

    # Benchmark Selectolax (Lexbor C-engine) vs BS4 parsing speed on Circular 13730 HTML
    t0 = time.time()
    tree = LexborHTMLParser(raw_html)
    _ = len(tree.css("table"))
    selectolax_ms = round((time.time() - t0) * 1000, 3)

    t1 = time.time()
    soup = BeautifulSoup(raw_html, "html.parser")
    _ = len(soup.find_all("table"))
    bs4_ms = round((time.time() - t1) * 1000, 3)
    logger.info("Parser speed benchmark: Selectolax=%.3f ms vs BS4=%.3f ms", selectolax_ms, bs4_ms)

    html_tables: List[Dict[str, Any]] = []
    md_lines = [
        "# Method 3 Output: Deterministic HTML (2D Grid) + PDF (pdfplumber) Tables",
        "",
        f"- **Selectolax parse time:** {selectolax_ms} ms | **BS4 parse time:** {bs4_ms} ms",
        "",
        "## HTML Tables Extracted",
        "",
    ]

    for tbl in manifest.get("tables", []):
        parsed = _unfold_html_table(tbl["raw_html"])
        html_tables.append({"table_id": tbl["table_id"], **parsed})
        md_lines.extend([
            f"### {tbl['table_id']} (`{parsed['rows']}x{parsed['cols']}` | merged={parsed['is_merged']})",
            "",
            parsed["markdown"],
            "",
        ])

    # Extract tables from first 15 pages of PDF via pdfplumber (fast sample scan)
    pdf_tables: List[Dict[str, Any]] = []
    if RAW_PDF_PATH.exists():
        t_pdf = time.time()
        with pdfplumber.open(str(RAW_PDF_PATH)) as pdf:
            for p_no, page in enumerate(pdf.pages, start=1):
                for idx, raw_rows in enumerate(page.extract_tables() or [], start=1):
                    cleaned = [
                        [re.sub(r"\s+", " ", (c or "").replace("\n", " ")).strip().replace("|", "\\|") for c in row]
                        for row in raw_rows
                        if row and any(c for c in row)
                    ]
                    if cleaned:
                        pdf_tables.append({
                            "page": p_no,
                            "table_index": idx,
                            "rows": len(cleaned),
                            "cols": len(cleaned[0]),
                            "data": cleaned,
                        })
        logger.info("pdfplumber extracted %d tables across PDF pages in %.2fs", len(pdf_tables), time.time() - t_pdf)

    payload = {
        "method": "method_3_tables_structured",
        "selectolax_ms": selectolax_ms,
        "bs4_ms": bs4_ms,
        "html_tables_count": len(html_tables),
        "html_tables": html_tables,
        "pdf_tables_count": len(pdf_tables),
        "pdf_tables_sample": pdf_tables[:5],
    }

    (OUTPUTS_DIR / "method_3_tables.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (OUTPUTS_DIR / "method_3_tables.md").write_text("\n".join(md_lines), encoding="utf-8")
    logger.info("METHOD 3 COMPLETE: %d HTML tables, %d PDF tables", len(html_tables), len(pdf_tables))
    return payload


if __name__ == "__main__":
    run_table_extraction()
