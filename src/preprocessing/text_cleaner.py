"""
========================================================================================
VERBATIM HTML & PDF TEXT CLEANER
File: src/preprocessing/text_cleaner.py
========================================================================================
PURPOSE:
Converts cleaned RBI HTML DOM (already containing [[IMAGE_REF]] and [[TABLE_REF]]
anchors) into structured Markdown text while preserving 100% of original legal wording,
paragraph numbering, headings, lists, and external circular links.

Also extracts clean digital text from PDF enclosures when source_strategy ==
"HTML_COVER_PLUS_PDF" (e.g., 328-page Master Circular 12815) and generates Synthetic
Metadata Cards for unlinked NONE withdrawn records.
"""

import re
import unicodedata
from pathlib import Path
from typing import List, Optional

import pymupdf
from bs4 import BeautifulSoup, NavigableString, Tag


def normalize_unicode_line(text: str) -> str:
    """Normalizes non-breaking spaces and stray horizontal whitespace without dropping newlines."""
    text = unicodedata.normalize("NFKD", text)
    lines = []
    for line in text.splitlines():
        cleaned = re.sub(r"[ \t]+", " ", line).strip()
        if cleaned:
            lines.append(cleaned)
    return "\n".join(lines)


def _inline_to_markdown(tag: Tag, base_url: str) -> str:
    """Renders inline formatting inside a paragraph or list item, preserving links and <br>."""
    from urllib.parse import urljoin

    parts: List[str] = []

    def _walk_inline(node: AnyNode) -> None:
        if isinstance(node, NavigableString):
            txt = unicodedata.normalize("NFKD", str(node))
            parts.append(txt)
            return
        if not isinstance(node, Tag):
            return

        name = node.name.lower()
        if name == "br":
            parts.append("\n")
        elif name == "a":
            href = (node.get("href") or "").strip()
            inner = " ".join(unicodedata.normalize("NFKD", node.get_text(" ", strip=True)).split())
            if not inner:
                return
            if href and not href.startswith("#") and not href.lower().startswith("javascript"):
                abs_url = urljoin(base_url or "https://www.rbi.org.in/Scripts/", href)
                parts.append(f"[{inner}]({abs_url})")
            else:
                parts.append(inner)
        elif name in ("b", "strong") and len(node.get_text(strip=True)) < 120:
            inner = unicodedata.normalize("NFKD", node.get_text(" ", strip=True))
            # Avoid bolding entire paragraphs or already-anchor tags
            if inner and not inner.startswith("[["):
                parts.append(f"**{' '.join(inner.split())}**")
        else:
            for ch in node.children:
                _walk_inline(ch)

    _walk_inline(tag)
    joined = "".join(parts)
    # Clean horizontal whitespace line by line while preserving intentional <br> newlines
    cleaned_lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in joined.splitlines()]
    return "\n".join(ln for ln in cleaned_lines if ln)


AnyNode = object


def _strip_top_pdf_header(soup: Tag) -> None:
    """Removes RBI's top PDF download icon row (APDF_...) and scripts/styles."""
    for junk in soup.find_all(["script", "style"]):
        junk.decompose()
    for a in list(soup.find_all("a", id=re.compile(r"^APDF_"))):
        tr = a.find_parent("tr")
        if tr:
            tr.decompose()
        else:
            a.decompose()


def html_dom_to_markdown_blocks(
    soup: BeautifulSoup,
    base_url: str,
    circular_title: str = "",
) -> str:
    """
    Walks remaining clean HTML DOM in exact reading order and renders Markdown blocks.
    Table and Image tags have already been replaced with [[TABLE_REF]] and [[IMAGE_REF]].
    """
    _strip_top_pdf_header(soup)

    # Prefer inner circular content table cell if wrapped inside RBI's standard table.td shell
    body_wrapper = soup.find("table", class_="td")
    root = body_wrapper if body_wrapper else soup

    blocks: List[str] = []
    seen_title = False

    def _walk(node: AnyNode) -> None:
        nonlocal seen_title
        if isinstance(node, NavigableString):
            txt = normalize_unicode_line(str(node))
            if txt:
                blocks.append(txt)
            return
        if not isinstance(node, Tag):
            return

        name = node.name.lower()
        if name == "hr":
            blocks.append("---")
            return

        if name in ("h1", "h2", "h3", "h4", "h5", "h6"):
            level = int(name[1])
            txt = " ".join(normalize_unicode_line(node.get_text(" ", strip=True)).splitlines())
            if txt:
                blocks.append(f"{'#' * level} {txt}")
            return

        if name in ("ol", "ul"):
            is_ordered = name == "ol"
            ol_type = (node.get("type") or "1").strip()
            idx = 0
            for li in node.find_all("li"):
                idx += 1
                txt = _inline_to_markdown(li, base_url)
                if not txt:
                    continue
                if is_ordered:
                    prefix = f"{idx}."
                    if ol_type == "i":
                        roman = ["i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x"]
                        prefix = f"{roman[idx - 1]}." if idx <= len(roman) else f"({idx})"
                    blocks.append(f"{prefix} {txt}")
                else:
                    blocks.append(f"- {txt}")
            return

        if name == "p":
            txt = _inline_to_markdown(node, base_url)
            if not txt:
                return
            if txt.startswith("[[IMAGE_REF:") or txt.startswith("[[TABLE_REF:"):
                blocks.append(txt)
                return

            classes = [c.lower() for c in (node.get("class") or [])]
            if "head" in classes:
                plain = re.sub(r"^\*\*|\*\*$", "", txt).strip()
                if circular_title and plain == circular_title and not seen_title:
                    seen_title = True
                    blocks.append(f"# {plain}")
                elif str(node.get("align") or "").lower() == "center":
                    blocks.append(f"## {plain}")
                else:
                    blocks.append(f"### {plain}")
            else:
                blocks.append(txt)
            return

        # For remaining layout containers (div, table, tbody, tr, td), recurse sequentially
        for ch in node.children:
            _walk(ch)

    _walk(root)

    # Collapse duplicate adjacent blank lines while keeping clean paragraph separation
    clean_blocks = [b.strip() for b in blocks if b and b.strip()]
    return "\n\n".join(clean_blocks)


def extract_clean_pdf_text(pdf_path: Path) -> tuple[str, int]:
    """
    Extracts structured plain text from an official digital PDF sorted top-to-bottom,
    stripping standalone page-number footers while keeping exact regulatory wording.
    """
    doc = pymupdf.open(str(pdf_path))
    pages_out: List[str] = []
    page_count = len(doc)

    for page_no, page in enumerate(doc, start=1):
        blocks = page.get_text("blocks")
        # Sort vertically (y0) then horizontally (x0)
        blocks_sorted = sorted(blocks, key=lambda b: (round(b[1], 1), round(b[0], 1)))
        page_lines: List[str] = []
        for b in blocks_sorted:
            if len(b) >= 5 and isinstance(b[4], str):
                raw_txt = unicodedata.normalize("NFKD", b[4]).strip()
                # Skip standalone page number badges at bottom/top
                if re.fullmatch(r"(?:Page\s*)?\d{1,4}(?:\s*of\s*\d{1,4})?", raw_txt, re.IGNORECASE):
                    continue
                if raw_txt:
                    norm = normalize_unicode_line(raw_txt)
                    if norm:
                        page_lines.append(norm)
        if page_lines:
            pages_out.append(f"<!-- PDF_PAGE: {page_no} -->\n" + "\n\n".join(page_lines))

    return "\n\n".join(pages_out), page_count


def build_synthetic_metadata_card(
    title: str,
    issue_date: str,
    department: str,
    circular_number: str,
    sub_category: str,
    lifecycle_status: str,
) -> str:
    """Generates clean searchable text for unlinked NONE withdrawn records."""
    ref = circular_number or "Not assigned on portal"
    return (
        f"# {title}\n\n"
        f"- **Status:** {lifecycle_status} ({sub_category})\n"
        f"- **Date:** {issue_date}\n"
        f"- **Department:** {department}\n"
        f"- **Circular Number:** {ref}\n\n"
        f"On {issue_date}, the Reserve Bank of India ({department}) listed this circular "
        f"under **{sub_category}** without an attached PDF or webpage text on the RBI portal."
    )
