"""
========================================================================================
WRAPPER FILTER & DATA TABLE EXTRACTOR (FLAT + MERGED 2D GRID + AGENT HOOK)
File: src/preprocessing/table_extractor.py
========================================================================================
PURPOSE:
1. Distinguishes legacy RBI outer layout wrapper tables (width="100%", class="td")
   from genuine content data tables (class="tablebg", nested_tables == 0).
2. Unfolds merged cells (rowspan / colspan) onto a deterministic 2D matrix grid while
   preserving inline regulatory links inside table cells.
3. Routes complex merged tables through AgentRouter for executive summaries, and replaces
   each real table in-place inside the DOM with [[TABLE_REF: <table_id>]].
"""

import re
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin

from bs4 import NavigableString, Tag

from .agent_router import AgentRouter


@dataclass
class ExtractedTable:
    """Structured table asset with dual Markdown/HTML/JSONB representations."""

    table_id: str
    doc_uid: str
    circular_id: Optional[str]
    sequence_no: int
    row_count: int
    col_count: int
    is_complex_merged: bool
    extraction_method: str
    anchor_marker: str
    table_markdown: str
    table_html: str
    table_json: Dict[str, Any]
    agent_status: str
    agent_summary: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _cell_to_markdown(cell: Tag, base_url: str) -> str:
    """Converts a single <td>/<th> cell to clean single-line text preserving links."""
    parts: List[str] = []

    def _walk(node: Any) -> None:
        if isinstance(node, NavigableString):
            s = str(node)
            if s.strip():
                parts.append(" ".join(s.split()))
            return
        if not isinstance(node, Tag):
            return
        if node.name == "a":
            href = (node.get("href") or "").strip()
            txt = " ".join(node.get_text(" ", strip=True).split())
            if txt:
                if href and not href.startswith("#") and not href.lower().startswith("javascript"):
                    abs_href = urljoin(base_url or "https://www.rbi.org.in/Scripts/", href)
                    parts.append(f"[{txt}]({abs_href})")
                else:
                    parts.append(txt)
            return
        for ch in node.children:
            _walk(ch)

    _walk(cell)
    joined = " ".join(parts).replace("\xa0", " ").strip()
    joined = re.sub(r"\s+", " ", joined)
    return joined.replace("|", "\\|")


def _is_real_data_table(table: Tag) -> bool:
    """Returns True only for genuine content tables, excluding RBI layout boxes."""
    if len(table.find_all("table")) > 0:
        return False

    classes = [c.lower() for c in (table.get("class") or [])]
    rows = table.find_all("tr", recursive=False)
    if not rows:
        tbody = table.find("tbody", recursive=False)
        rows = tbody.find_all("tr", recursive=False) if tbody else table.find_all("tr")

    if not rows:
        return False

    # Outer prose wrapper pattern seen in circulars without inner tables (e.g. 13748, circular_6)
    if "td" in classes and len(rows) == 1:
        cells = rows[0].find_all(["td", "th"], recursive=False)
        if len(cells) <= 1:
            return False

    # Single-cell PDF download button bar
    if len(rows) == 1 and rows[0].find("a", id=re.compile(r"^APDF_")):
        return False

    max_cols = max((len(r.find_all(["td", "th"], recursive=False)) for r in rows), default=0)
    if max_cols >= 2:
        return True
    if "tablebg" in classes and len(rows) >= 2:
        return True
    return False


def _unfold_html_table_to_grid(table: Tag, base_url: str) -> tuple[List[List[str]], bool]:
    """Resolves rowspan and colspan attributes into a complete 2D grid matrix."""
    rows = table.find_all("tr")
    grid_map: Dict[tuple[int, int], str] = {}
    max_cols = 0
    is_merged = False

    for r_idx, tr in enumerate(rows):
        cells = tr.find_all(["td", "th"], recursive=False)
        c_idx = 0
        for cell in cells:
            while (r_idx, c_idx) in grid_map:
                c_idx += 1

            rs = max(1, int(cell.get("rowspan") or 1))
            cs = max(1, int(cell.get("colspan") or 1))
            if rs > 1 or cs > 1:
                is_merged = True

            val = _cell_to_markdown(cell, base_url)
            for dr in range(rs):
                for dc in range(cs):
                    grid_map[(r_idx + dr, c_idx + dc)] = val

            c_idx += cs
            max_cols = max(max_cols, c_idx)

    total_rows = max((r for r, _ in grid_map.keys()), default=-1) + 1
    matrix: List[List[str]] = []
    for r in range(total_rows):
        row_vals = [grid_map.get((r, c), "") for c in range(max_cols)]
        if any(v for v in row_vals):
            matrix.append(row_vals)
    return matrix, is_merged


def _matrix_to_markdown(matrix: List[List[str]]) -> str:
    """Converts a 2D unfolded cell matrix into a GitHub-Flavored Markdown table."""
    if not matrix:
        return ""
    col_count = max(len(r) for r in matrix)
    normalized = [r + [""] * (col_count - len(r)) for r in matrix]

    caption = ""
    if col_count >= 2 and len(normalized) >= 3 and len(set(normalized[0])) == 1 and normalized[0][0]:
        caption = f"**{normalized[0][0]}**\n\n"
        normalized = normalized[1:]

    header = normalized[0]
    sep = [":---"] * col_count
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(sep) + " |",
    ]
    for row in normalized[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return caption + "\n".join(lines)


def _clean_semantic_table_html(table: Tag) -> str:
    """Strips legacy visual attributes while preserving rowspan/colspan semantics."""
    lines = ["<table>"]
    for tr in table.find_all("tr"):
        lines.append("  <tr>")
        for cell in tr.find_all(["td", "th"], recursive=False):
            tag_name = "th" if (cell.name == "th" or "head" in (tr.get("class") or [])) else "td"
            attrs = []
            if cell.get("rowspan"):
                attrs.append(f'rowspan="{cell["rowspan"]}"')
            if cell.get("colspan"):
                attrs.append(f'colspan="{cell["colspan"]}"')
            attr_str = (" " + " ".join(attrs)) if attrs else ""
            text = re.sub(r"\s+", " ", cell.get_text(" ", strip=True).replace("\xa0", " ")).strip()
            lines.append(f"    <{tag_name}{attr_str}>{text}</{tag_name}>")
        lines.append("  </tr>")
    lines.append("</table>")
    return "\n".join(lines)


def extract_tables_from_html(
    soup: Tag,
    doc_uid: str,
    circular_id: Optional[str],
    circular_title: str,
    base_url: str,
    agent_router: AgentRouter,
) -> List[ExtractedTable]:
    """
    Finds all real content tables in HTML DOM, converts them cleanly (handling merged cells),
    and replaces each table in place with [[TABLE_REF: <table_id>]].
    """
    extracted: List[ExtractedTable] = []
    seq = 0

    # Iterate snapshot list since we mutate the DOM
    for table in list(soup.find_all("table")):
        if not _is_real_data_table(table):
            continue

        matrix, is_merged = _unfold_html_table_to_grid(table, base_url)
        if not matrix:
            continue

        seq += 1
        table_id = f"{doc_uid}_tbl_{seq:02d}"
        anchor = f"[[TABLE_REF: {table_id}]]"
        table_md = _matrix_to_markdown(matrix)
        semantic_html = _clean_semantic_table_html(table)

        headers = matrix[0]
        json_payload = {
            "headers": headers,
            "rows": [dict(zip(headers, r)) for r in matrix[1:]] if len(matrix) > 1 and len(set(headers)) == len(headers) else matrix[1:],
        }

        if is_merged:
            agent_res = agent_router.summarize_complex_table(semantic_html, table_md, circular_title)
            agent_status = agent_res.get("agent_status", "OFFLINE_DETERMINISTIC_UNFOLD")
            agent_summary = agent_res.get("summary", "")
            extraction_method = "AGENT_REASONED" if agent_status == "AGENT_ENRICHED" else "DETERMINISTIC_2D_UNFOLD"
        else:
            agent_status = "NOT_NEEDED_SIMPLE_TABLE"
            agent_summary = ""
            extraction_method = "DETERMINISTIC_FLAT"

        marker_tag = soup.new_tag("p")
        marker_tag.string = anchor
        table.replace_with(marker_tag)

        extracted.append(
            ExtractedTable(
                table_id=table_id,
                doc_uid=doc_uid,
                circular_id=circular_id,
                sequence_no=seq,
                row_count=len(matrix),
                col_count=max((len(r) for r in matrix), default=0),
                is_complex_merged=is_merged,
                extraction_method=extraction_method,
                anchor_marker=anchor,
                table_markdown=table_md,
                table_html=semantic_html,
                table_json=json_payload,
                agent_status=agent_status,
                agent_summary=agent_summary,
            )
        )

    return extracted
